"""Compare a closed 2027 quarter with the same 2026 quarter."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import tempfile

import duckdb

from update_year_close import BERLIN, ROOT, digest, read_json, require, replace_doc_section
from build_fixture import fixture_market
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
    old = metrics(baseline_db, *quarter_bounds(2026, quarter))

    output = args.output.resolve()
    require(not output.exists(), f"{output} already exists. Use a new revision directory.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{output.name}-", dir=output.parent) as temp:
        staged = Path(temp) / "quarter"
        staged.mkdir()
        if args.synthetic:
            current_db = fixture_market(staged, start=start, close=end)
        else:
            current_db = staged / "smard.duckdb"
            observations, _ = download_windows(staged, [(start, end)], False)
            seed_warehouse(current_db, observations, "quarter", start, end)
            build_models(current_db, staged)
            quality = check_and_summarize(current_db, "quarter", start, end)
            (staged / "quality_summary.json").write_text(json.dumps(quality, indent=2) + "\n", encoding="utf-8")
        new = metrics(current_db, start, end)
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
        lines += ["", "[SMARD market data](https://www.smard.de/en/downloadcenter/download-market-data/)"]
        draft = staged / "quarter_findings.md"
        draft.write_text("\n".join(lines) + "\n", encoding="utf-8")
        (staged / "quarter_manifest.json").write_text(json.dumps({
            "data_status": status, "quarter": quarter, "from": str(start), "to_exclusive": str(end),
            "baseline_market_sha256": digest(baseline_db), "draft_sha256": digest(draft),
        }, indent=2) + "\n", encoding="utf-8")
        require(not output.exists(), f"{output} appeared while building. Use a different directory.")
        staged.rename(output)
    print(f"Quarterly 2027 comparison saved to {output}")


def apply(args):
    source = args.quarter_root.resolve()
    manifest = read_json(source / "quarter_manifest.json")
    require(manifest["data_status"] == "historical", "Synthetic quarterly findings cannot be published")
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

