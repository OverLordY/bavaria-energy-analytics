"""Compare a closed 2027 quarter with the same 2026 quarter."""

import argparse
from calendar import month_abbr
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import tempfile

import duckdb

from update_year_close import BERLIN, ROOT, digest, read_json, require, replace_doc_section
from build_fixture import fixture_market
from quarter_layers import build_drivers, build_weather
from run_smard import build_models, check_and_summarize, seed_warehouse
from smard import download_windows, midnight


def quarter_bounds(year, quarter):
    start = date(year, 1 + (quarter - 1) * 3, 1)
    end = date(year + (quarter == 4), 1 if quarter == 4 else start.month + 3, 1)
    return start, end


def metrics(path, start, end):
    with duckdb.connect(str(path), read_only=True) as db:
        rows = db.execute("""SELECT resolution_minutes, count(*), sum(expected_hours), sum(priced_hours),
            sum(negative_hours), sum(price_time_integral) / sum(priced_hours),
            sum(pv_revenue_proxy_eur) / sum(priced_pv_mwh)
            FROM market.mart_market_monthly
            WHERE market_month >= ? AND market_month < ?
            GROUP BY resolution_minutes ORDER BY resolution_minutes DESC""", [start, end]).fetchall()
    hours = (midnight(end) - midnight(start)).total_seconds() / 3600
    require([row[:4] for row in rows] == [(60, 3, hours, hours), (15, 3, hours, hours)],
            f"Missing priced intervals in {start} through {end} (exclusive)")
    return rows


def checked_weather(baseline, manifest, synthetic):
    folder = baseline / "weather" / manifest["release"]
    path = folder / "forchheim_ghi_hourly.csv"
    metadata = folder / "forchheim_ghi_manifest.json"
    expected = manifest["sha256"]
    for artifact in (path, metadata):
        require(expected.get(artifact.relative_to(baseline).as_posix()) == digest(artifact),
                f"Use the verified annual Forchheim archive: {artifact.name}")
    source = read_json(metadata)
    require(source["data_status"] == ("synthetic" if synthetic else "historical_satellite_estimate")
            and source["delivery_through"] == "2026-12-31" and source["csv_sha256"] == digest(path),
            "The 2026 weather source must match the verified annual release")
    return path, source


def driver_findings(rows, largest):
    old, new = rows
    fields = (
        ("Hourly prices paired with Forchheim irradiance", "ghi_hours", ",d"),
        ("Hours with Forchheim irradiance ≥300 W/m²", "ghi_ge_300_hours", ",d"),
        ("Negative-price hours with irradiance ≥300 W/m²", "negative_and_ghi_ge_300_hours", ",d"),
        ("Mean German residual load, GW", "mean_residual_gw", ",.2f"),
    )
    lines = [f"| {label} | {old[key]:{spec}} | {new[key]:{spec}} |" for label, key, spec in fields]
    lines += ["", f"Hourly negative prices accounted for **{old['negative_hours']:,}/{old['price_hours']:,}** "
              f"priced hours in 2026 and **{new['negative_hours']:,}/{new['price_hours']:,}** in 2027. "
              f"The share changed by **{100 * (new['negative_hours'] / new['price_hours'] - old['negative_hours'] / old['price_hours']):+.2f} percentage points**."]
    month, hour, change, old_neg, old_total, new_neg, new_total = largest
    lines += ["", "Residual load is German demand minus German PV and onshore and offshore wind. "
              "Forchheim irradiance describes one site. Prices apply to the Germany–Luxembourg bidding zone."]
    if change:
        lines += ["", f"The largest month-by-hour change in negative-price share was **{month_abbr[month]} "
                  f"{hour:02d}:00** in Europe/Berlin ({change:+.2f} percentage points, "
                  f"{old_neg}/{old_total} hours in 2026 and {new_neg}/{new_total} in 2027)."]
    else:
        lines += ["", "No month-by-hour cell changed in negative-price share."]
    return lines


def build(args):
    quarter = args.quarter
    start, end = quarter_bounds(2027, quarter)
    require(args.synthetic or datetime.now(BERLIN).date() >= end,
            f"Q{quarter} 2027 closes on {end} in Europe/Berlin")
    baseline = args.baseline.resolve()
    manifest = read_json(baseline / "year_close_manifest.json")
    status = "synthetic" if args.synthetic else "historical"
    baseline_db = baseline / "history/smard.duckdb"
    require(manifest["data_status"] == status and manifest["market_intervals"] == {"60": 43824, "15": 43876}
            and manifest["sha256"]["history/smard.duckdb"] == digest(baseline_db),
            "Use the validated 2026 close of the same data type")
    prior_start, prior_end = quarter_bounds(2026, quarter)
    dates = (prior_start, prior_end - timedelta(days=1), start, end - timedelta(days=1))
    prior_weather, prior_source = checked_weather(baseline, manifest, args.synthetic)
    old = metrics(baseline_db, prior_start, prior_end)

    output = args.output.resolve()
    require(not output.exists(), f"{output} already exists. Use a new revision directory.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{output.name}-", dir=output.parent) as temp:
        staged = Path(temp) / "quarter"
        staged.mkdir()
        if args.synthetic:
            current_db = fixture_market(staged, start=start, close=end)
        else:
            history = staged / "history"
            current_db = history / "smard.duckdb"
            observations, _ = download_windows(history, [(start, end)], False)
            seed_warehouse(current_db, observations, "quarter", start, end)
            build_models(current_db, history)
            quality = check_and_summarize(current_db, "quarter", start, end)
            (history / "quality_summary.json").write_text(json.dumps(quality, indent=2) + "\n", encoding="utf-8")
        new = metrics(current_db, start, end)
        weather = build_weather(staged / "weather", prior_weather, prior_source, dates, synthetic=args.synthetic)
        coverage, largest = build_drivers(staged / "price-drivers", baseline_db, current_db,
                                          weather, dates, synthetic=args.synthetic)
        require([(row["delivery_year"], row["price_hours"], row["negative_hours"]) for row in coverage]
                == [(2026, old[0][2], old[0][4]), (2027, new[0][2], new[0][4])],
                "Quarterly Price drivers do not reconcile to the hourly market")
        lines = [
            f"#### Q{quarter} 2027 vs Q{quarter} 2026",
            "",
            "**Synthetic rehearsal.**" if args.synthetic else
            f"Closed market window to {end} exclusive in Europe/Berlin. Compared with the same quarter of 2026.",
            "",
            "| Metric | 2026 | 2027 |",
            "| --- | ---: | ---: |",
        ]
        for earlier, later in zip(old, new, strict=True):
            basis = "Hourly" if earlier[0] == 60 else "Native 15-minute"
            for index, label in ((4, "negative-price hours"), (5, "mean day-ahead price, €/MWh"),
                                 (6, "German PV capture-price proxy, €/MWh")):
                lines.append(f"| {basis} {label} | {earlier[index]:,.2f} | {later[index]:,.2f} |")
        lines += driver_findings(coverage, largest)
        lines += ["", "[SMARD market data](https://www.smard.de/en/downloadcenter/download-market-data/)"]
        draft = staged / "quarter_findings.md"
        draft.write_text("\n".join(lines) + "\n", encoding="utf-8")
        provenance = current_db.parent / "source_manifest.json"
        artifacts = [draft, current_db, current_db.parent / "quality_summary.json",
                     *weather.parent.rglob("*.csv"), *weather.parent.rglob("*.json"),
                     *(staged / "price-drivers").iterdir()]
        if provenance.is_file():
            artifacts.append(provenance)
        (staged / "quarter_manifest.json").write_text(json.dumps({
            "data_status": status, "quarter": quarter, "from": str(start), "to_exclusive": str(end),
            "baseline_from": str(prior_start), "baseline_to_exclusive": str(prior_end), "time_zone": "Europe/Berlin",
            "baseline_market_sha256": digest(baseline_db), "draft_sha256": digest(draft),
            "baseline_weather_sha256": digest(prior_weather),
            "matched_driver_hours": {row["delivery_year"]: row["price_hours"] for row in coverage},
            "sha256": {file.relative_to(staged).as_posix(): digest(file) for file in sorted(artifacts)},
        }, indent=2) + "\n", encoding="utf-8")
        require(not output.exists(), f"{output} appeared while building. Use a different directory.")
        staged.rename(output)
    print(f"Quarterly 2027 comparison saved to {output}")


def apply(args):
    source = args.quarter_root.resolve()
    manifest = read_json(source / "quarter_manifest.json")
    require(manifest["data_status"] == "historical", "Synthetic quarterly findings cannot be published")
    for relative, expected in manifest.get("sha256", {}).items():
        require(digest(source / relative) == expected, f"Archived output changed: {relative}")
    draft = source / "quarter_findings.md"
    require(digest(draft) == manifest["draft_sha256"], "Quarterly draft does not match the reviewed release")
    quarter = manifest["quarter"]
    require(quarter in (1, 2, 3, 4), "Expected a 2027 calendar quarter")
    start, end = "<!-- quarterly:start -->", "<!-- quarterly:end -->"
    doc = ROOT / "docs/PROJECT_FINDINGS.md"
    text = doc.read_text(encoding="utf-8")
    require(text.count(start) == text.count(end) == 1, "Expected one quarterly section")
    block = text.split(start, 1)[1].split(end, 1)[0]
    sections = []
    for value in (1, 2, 3, 4):
        opening, closing = f"<!-- 2027-Q{value}:start -->", f"<!-- 2027-Q{value}:end -->"
        if value == quarter:
            sections.append(f"{opening}\n{draft.read_text(encoding='utf-8').strip()}\n{closing}")
        elif opening in block and closing in block:
            sections.append(opening + block.split(opening, 1)[1].split(closing, 1)[0] + closing)
    replace_doc_section(start, end, "### 2027 quarterly market updates\n\n" + "\n\n".join(sections))
    print("Updated the shared quarterly findings section. Review the diff before committing it to GitHub.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    download = commands.add_parser("build", help="Download and compare one closed quarter")
    download.add_argument("--quarter", type=int, choices=(1, 2, 3, 4), required=True)
    download.add_argument("--baseline", type=Path, required=True, help="Validated 2026 annual release")
    download.add_argument("--output", type=Path, required=True, help="New local quarterly release directory")
    download.add_argument("--synthetic", action="store_true", help="Offline rehearsal with a synthetic annual baseline")
    download.set_defaults(action=build)
    promote = commands.add_parser("apply-findings", help="Update the shared quarterly section from a reviewed release")
    promote.add_argument("--quarter-root", type=Path, required=True)
    promote.set_defaults(action=apply)
    args = parser.parse_args()
    try:
        args.action(args)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Quarterly update stopped: {error}\n")


if __name__ == "__main__":
    main()

