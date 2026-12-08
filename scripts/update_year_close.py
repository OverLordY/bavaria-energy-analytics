"""Build a versioned 2026 close and promote reviewed aggregate findings."""

import argparse
import csv
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ingestion"))
from export_bi_marts import build as export_bi

BASE_RELEASE = "2026-12-02"
CLOSE = date(2027, 1, 1)
BERLIN = ZoneInfo("Europe/Berlin")
START = "<!-- year-close:start -->"
END = "<!-- year-close:end -->"
EXPECTED = {"60": 43824, "15": 43876}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(script, *args):
    subprocess.run([sys.executable, "-X", "utf8", str(ROOT / script), *map(str, args)], cwd=ROOT, check=True)


def seed_archive(source, target):
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        for path in source.iterdir():
            destination = target / path.name
            if path.is_file() and not destination.exists():
                shutil.copy2(path, destination)


def historical_inputs(args, output, cache):
    source = args.source_data.resolve()
    old_pvgis = source / "bankability" / args.source_release / "raw/pvgis"
    history = cache / "history"
    seed_archive(source / "history/source_csv", history / "source_csv")
    run("ingestion/run_smard.py", "history", "--from-year", 2022, "--through-year", 2026, "--data-dir", cache)

    if args.pvgis:
        profiles = args.pvgis.resolve()
    else:
        profiles = cache / "pvgis"
        seed_archive(old_pvgis, profiles)
        for product in ("SARAH-3", "ERA5"):
            run("scenarios/download_pvgis.py", "--assumptions", ROOT / "scenarios/bankability_assumptions.json",
                "--output", profiles, "--dataset", product, "--from-year", 2022, "--through-year", 2026)

    for year in range(2022, 2027):
        for prefix in ("pvgis6", "pvgis6_era5"):
            metadata = profiles / f"{prefix}_{year}.source.json"
            require(metadata.is_file(), f"Missing {metadata}. Supply the complete verified PVGIS archive with --pvgis.")
            source_info = read_json(metadata)
            require(source_info.get("data_status", "historical") == "historical"
                    and source_info.get("url", "").startswith("https://photovoltaic-geographic-information-system.ec.europa.eu/"),
                    f"Expected an archived JRC PVGIS response in {metadata}")

    (output / "history").mkdir()
    for name in ("smard.duckdb", "quality_summary.json", "source_manifest.json"):
        shutil.copy2(history / name, output / "history" / name)
    return output / "history/smard.duckdb", profiles


def historical_release(args, output, cache):
    source = args.source_data.resolve()
    geo = (args.geo_dir or source / "geo" / args.source_release).resolve()
    redispatch = (args.redispatch_dir or source / "redispatch" / args.source_release).resolve()
    geo_db, geometry = geo / "bavaria_geo.duckdb", geo / "bavaria_kreise.geojson"
    redispatch_db = redispatch / "redispatch.duckdb"
    for artifact in (geo_db, geometry, redispatch_db):
        require(artifact.is_file(), f"Missing {artifact}. Provide a built --geo-dir or --redispatch-dir.")
    market, pv = historical_inputs(args, output, cache)
    battery, procurement = [output / kind / args.release for kind in ("bankability", "procurement")]
    common = ("--market-db", market, "--through-year", 2026)
    run("scenarios/run_bankability.py", *common, "--pvgis", pv, "--assumptions",
        ROOT / "scenarios/bankability_assumptions.json", "--output", battery)
    run("scenarios/run_procurement.py", *common, "--bankability-db", battery / "bankability.duckdb",
        "--assumptions", ROOT / "scenarios/procurement_assumptions.json", "--output", procurement)
    export_bi(market, geo_db, redispatch_db, geometry, output / "bi" / args.release, release=args.release)


def curtailment_comparison(path):
    by_month = {row["month_start"][:7]: float(row["pv_reduction_gwh"])
                for row in read_csv(path) if row["pv_reduction_gwh"]}
    matched = []
    for month in range(1, 13):
        keys = [f"{year}-{month:02d}" for year in (2025, 2026)]
        if any(key not in by_month for key in keys):
            break
        matched.append(tuple(by_month[key] for key in keys))
    if not matched:
        return None
    old, new = map(sum, zip(*matched))
    return {"matched_months": len(matched), "gwh_2025": old, "gwh_2026": new}


def findings(output, release, synthetic):
    market_quality_path = output / "history/quality_summary.json"
    bi = output / "bi" / release
    battery = output / "bankability" / release
    procurement = output / "procurement" / release
    market_quality = read_json(market_quality_path)
    bi_manifest = read_json(bi / "bi_manifest.json")
    bank_quality = read_json(battery / "quality.json")
    procurement_quality = read_json(procurement / "quality.json")
    require(market_quality["modeled_intervals"] == EXPECTED
            and market_quality["end_local_exclusive"] == str(CLOSE), "Incorrect 2026 market coverage")
    require(bank_quality["intervals"] == bank_quality["distinct_intervals"] == 2 * EXPECTED["60"],
            "Incorrect battery interval coverage")
    require(procurement_quality["days_with_all_three_scenarios"] == 1826
            and procurement_quality["max_daily_demand_delta_mwh"] < 1e-8, "Procurement daily parity failed")
    require(bi_manifest["release"] == release
            and bi_manifest["data_status"] == ("synthetic" if synthetic else "historical"), "Release provenance mismatch")

    market = {str(r["market_year"]): r for r in market_quality["annual"]
              if r["resolution_minutes"] == 60 and r["market_year"] in (2025, 2026)}
    require(set(market) == {"2025", "2026"} and all(
        r["expected_intervals"] == r["priced_intervals"] == 8760 for r in market.values()
    ), "Annual findings require two fully priced years")
    bank = {r["market_year"]: r for r in read_csv(battery / "annual_comparison.csv")
            if r["market_year"] in market}
    require({year: row["year_role"] for year, row in bank.items()} == {"2025": "evaluation", "2026": "holdout"},
            "The 2026 holdout was not kept separate")
    config = read_json(battery / "assumptions.json")
    rate, life = (config["economics"][key] for key in ("capital_recovery_rate", "battery_life_years"))
    factor = rate / (1 - (1 + rate) ** -life) if rate else 1 / life
    costs = {(row["period_id"], row["scenario"]): row for row in read_csv(procurement / "period_comparison.csv")}
    parity = {row["period_id"]: row for row in read_csv(procurement / "ppa_break_even.csv")}
    grid = curtailment_comparison(bi / "bavaria_pv_redispatch.csv")

    def pairs(title, rows, key, digits=2):
        return "| " + " | ".join([title, *(f"{float(rows[year][key]):,.{digits}f}" for year in ("2025", "2026"))]) + " |"

    for row in bank.values():
        row["incremental_capex_ceiling_eur"] = max(0, float(row["delta_operating_eur"])) / factor

    lines = [
        "### 2026 full-year results vs 2025",
        "",
        "**Synthetic rehearsal.** These figures use generated inputs." if synthetic else
        "The 2026 results use the same hourly basis and model rules as 2025. The 2023 calibration and 2024–2025 evaluation remain separate.",
        "",
        "| Metric | 2025 | 2026 |",
        "| --- | ---: | ---: |",
        pairs("Mean day-ahead price, €/MWh", market, "mean_eur_mwh"),
        pairs("German PV capture-price proxy, €/MWh", market, "pv_capture_eur_mwh"),
        pairs("Negative-price hours, hourly series", market, "negative_hours", 0),
        pairs("Battery operating uplift, €/year", bank, "delta_operating_eur", 0),
        pairs("Battery change after capital recovery, €/year", bank, "delta_after_capital_recovery_eur", 0),
        pairs("Break-even incremental battery CAPEX, €", bank, "incremental_capex_ceiling_eur", 0),
        pairs("PPA parity versus spot, €/MWh", parity, "ppa_breakeven_vs_spot_eur_mwh"),
        pairs("PPA parity versus flexible spot, €/MWh", parity, "ppa_breakeven_vs_spot_flex_eur_mwh"),
    ]
    for key, caption in (("spot", "Spot"), ("ppa", "Fixed PPA + spot"), ("spot_flex", "Spot + flexibility")):
        rows = {year: costs[year, key] for year in ("2025", "2026")}
        lines += [pairs(f"{caption} average cost, €/MWh", rows, "comparison_eur_mwh"),
                  pairs(f"{caption} P95 daily cost, €/day", rows, "p95_daily_comparison_eur", 0)]
    if not synthetic and not market["2026"].get("published_source"):
        lines += ["", "SMARD source interval coverage is verified. The annual published benchmark comparison is pending."]
    if grid:
        month = date(2026, grid["matched_months"], 1).strftime("%B")
        old, new = grid["gwh_2025"], grid["gwh_2026"]
        lines += ["", f"Matched Bavarian PV curtailment from January through {month} was **{old:,.2f} GWh** "
                  f"in 2025 and **{new:,.2f} GWh** in 2026. SMARD coverage in this release ends in "
                  f"{bi_manifest['redispatch_smard_through_month']}. [SMARD regional grid data]"
                  "(https://www.smard.de/page/home/topic-article/46/222004/netzengpassmanagement-nach-energietraegern-und-bundeslaendern)"]
    lines += ["", "[SMARD market data](https://www.smard.de/en/downloadcenter/download-market-data/) · "
              "[Model assumptions and methods](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/PROJECT_METHODS.md)"]
    draft = output / "findings_2025_2026.md"
    draft.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (output / "year_close_manifest.json").write_text(json.dumps({
        "release": release, "data_status": bi_manifest["data_status"], "market_intervals": EXPECTED,
        "mastr_snapshot": bi_manifest["mastr_snapshot"], "redispatch_summaries_through": bi_manifest["redispatch_smard_through_month"],
        "redispatch_operator_through": bi_manifest["redispatch_tso_through"], "curtailment_comparison": grid,
        "sha256": {path.relative_to(output).as_posix(): digest(path) for path in (
            draft, market_quality_path, output / "history/smard.duckdb", bi / "bi_manifest.json",
            battery / "source_manifest.json", procurement / "source_manifest.json",
        )},
    }, indent=2) + "\n", encoding="utf-8")


def build(args):
    date_of_release = date.fromisoformat(args.release)
    require(date_of_release.isoformat() == args.release and date_of_release >= CLOSE,
            "Use an ISO release date on or after 2027-01-01")
    require(args.synthetic or datetime.now(BERLIN).date() >= CLOSE,
            "Full historical 2026 can be built from 2027-01-01 in Europe/Berlin. Use --synthetic for a rehearsal.")
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    require(not output.exists(), f"{output} already exists. Use a new release directory.")
    cache = output.with_name(output.name + "-inputs")
    lock = output.with_name(output.name + ".lock")
    try:
        lock.touch(exist_ok=False)
    except FileExistsError as error:
        raise ValueError(f"{lock} exists. Another build may be using this output and input cache.") from error
    try:
        with tempfile.TemporaryDirectory(prefix=f".{output.name}-", dir=output.parent) as temp:
            staged = Path(temp) / "release"
            if args.synthetic:
                run("scripts/build_fixture.py", "--output", staged, "--through-year", 2026, "--release", args.release)
            else:
                historical_release(args, staged, cache)
            findings(staged, args.release, args.synthetic)
            require(not output.exists(), f"{output} appeared while building. Choose another destination.")
            staged.rename(output)
    finally:
        lock.unlink()
    print(f"2026 close and reviewable findings saved to {output}")


def apply_findings(args):
    root = args.release_root.resolve()
    manifest = read_json(root / "year_close_manifest.json")
    require(manifest["data_status"] == "historical", "Synthetic findings cannot replace the published historical section")
    require(manifest["market_intervals"] == EXPECTED, "Expected a validated full 2026 market release")
    for relative, expected in manifest["sha256"].items():
        require(digest(root / relative) == expected, f"Archived output changed: {relative}")
    draft = root / "findings_2025_2026.md"
    bi = read_json(root / "bi" / manifest["release"] / "bi_manifest.json")
    require(bi["data_status"] == "historical", "The BI release must also be historical")
    replace_doc_section(START, END, draft.read_text(encoding="utf-8").strip())
    print("Updated the shared annual findings. Review the diff before committing it to GitHub.")


def replace_doc_section(start_marker, end_marker, body):
    doc = ROOT / "docs/PROJECT_FINDINGS.md"
    text = doc.read_text(encoding="utf-8")
    require(text.count(start_marker) == text.count(end_marker) == 1, "Expected exactly one matching findings section")
    start, end = text.index(start_marker) + len(start_marker), text.index(end_marker)
    require(start < end, "Invalid findings section ordering")
    replacement = text[:start] + "\n\n" + body + "\n\n" + text[end:]
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=doc.parent, delete=False) as file:
        temporary = Path(file.name)
        file.write(replacement)
    try:
        temporary.replace(doc)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    close = commands.add_parser("build", help="Download and validate 2026, run both scenarios, and build the review draft")
    close.add_argument("--release", required=True, help="ISO date used for the versioned marts")
    close.add_argument("--output", required=True, type=Path, help="New local release directory")
    close.add_argument("--source-data", default=ROOT / "data/local", type=Path)
    close.add_argument("--source-release", default=BASE_RELEASE)
    close.add_argument("--pvgis", type=Path, help="Complete verified PVGIS archive with source sidecars")
    close.add_argument("--geo-dir", type=Path, help="Optional rebuilt MaStR/BKG release, otherwise use the pinned snapshot")
    close.add_argument("--redispatch-dir", type=Path, help="Optional rebuilt Redispatch release, otherwise use the pinned snapshot")
    close.add_argument("--synthetic", action="store_true", help="Generate offline test data and mark draft ineligible for publication")
    close.set_defaults(action=build)
    publish = commands.add_parser("apply-findings", help="Replace the shared annual section with a reviewed historical draft")
    publish.add_argument("--release-root", type=Path, required=True)
    publish.set_defaults(action=apply_findings)
    args = parser.parse_args()
    try:
        args.action(args)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Year close stopped: {error}\n")


if __name__ == "__main__":
    main()

