"""Build a versioned 2026 close and promote reviewed aggregate findings."""

import argparse
import csv
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ingestion"))
from export_bi_marts import build as export_bi, export_price_intervals
from run_smard import build_snapshot
from smard import EXPORTS, download_history, get_export, write_json
from update_forchheim_weather import build as build_weather
from update_price_drivers import build_from_market
from update_price_explorer import recover_prices

BASE_RELEASE = "2026-12-02"
CLOSE = date(2027, 1, 1)
THROUGH = CLOSE - timedelta(days=1)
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


def seed_archive(source, target, pattern="*"):
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        for path in source.glob(pattern):
            destination = target / path.name
            if path.is_file() and not destination.exists():
                shutil.copy2(path, destination)


def historical_market(args, output, cache):
    source = args.source_data.resolve()
    history = cache / "history"
    source_csv = history / "source_csv"
    seed_archive(source / "history/source_csv", source_csv)
    previous_bi = source / "bi" / args.source_release / "bi_manifest.json"
    if previous_bi.is_file():
        previous_cutoff = read_json(previous_bi).get("price_explorer", {}).get("delivery_through")
        if previous_cutoff:
            previous_date = date.fromisoformat(previous_cutoff).isoformat()
            seed_archive(source / "price-explorer" / previous_date / "history/source_csv",
                         source_csv, "energy_charts_*.json")
    if args.refresh_smard:
        for kind in EXPORTS:
            get_export(kind, date(2026, 1, 1), CLOSE, source_csv, True)
    observations, manifest = download_history(history, 2022, 2026, False)
    market_start = date(2022, 1, 1)
    with tempfile.TemporaryDirectory(prefix="price-recovery-", dir=history) as temp:
        checked, _, recovery = recover_prices(observations, Path(temp), market_start, CLOSE)
        if recovery:
            manifest["price_recovery"] = {**recovery, "repaired_sha256": digest(checked)}
        quality = build_snapshot(history, checked, "history", market_start, CLOSE)
    check_market(quality)
    write_json(history / "source_manifest.json", manifest)

    (output / "history").mkdir()
    for name in ("smard.duckdb", "quality_summary.json", "source_manifest.json"):
        shutil.copy2(history / name, output / "history" / name)
    if recovery:
        seed_archive(source_csv, output / "history/source_csv", recovery["source_file"])
    return output / "history/smard.duckdb"


def historical_profiles(args, cache):
    source = args.source_data.resolve()
    old_pvgis = source / "bankability" / args.source_release / "raw/pvgis"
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

    return profiles


def historical_release(args, output, cache):
    source = args.source_data.resolve()
    geo = (args.geo_dir or source / "geo" / args.source_release).resolve()
    redispatch = (args.redispatch_dir or source / "redispatch" / args.source_release).resolve()
    geo_db, geometry = geo / "bavaria_geo.duckdb", geo / "bavaria_kreise.geojson"
    redispatch_db = redispatch / "redispatch.duckdb"
    for artifact in (geo_db, geometry, redispatch_db):
        require(artifact.is_file(), f"Missing {artifact}. Provide a built --geo-dir or --redispatch-dir.")
    if args.quarterly_baseline:
        baseline = args.quarterly_baseline.resolve()
        manifest = verify_release(baseline, "historical")
        for folder in ("history", "weather"):
            shutil.copytree(baseline / folder, output / folder)
        source_weather = output / "weather" / manifest["release"]
        if source_weather.name != args.release:
            source_weather.rename(source_weather.with_name(args.release))
        market = output / "history/smard.duckdb"
    else:
        market = historical_market(args, output, cache)
    pv = historical_profiles(args, cache)
    battery, procurement = [output / kind / args.release for kind in ("bankability", "procurement")]
    common = ("--market-db", market, "--through-year", 2026)
    run("scenarios/run_bankability.py", *common, "--pvgis", pv, "--assumptions",
        ROOT / "scenarios/bankability_assumptions.json", "--output", battery)
    run("scenarios/run_procurement.py", *common, "--bankability-db", battery / "bankability.duckdb",
        "--assumptions", ROOT / "scenarios/procurement_assumptions.json", "--output", procurement)
    export_bi(market, geo_db, redispatch_db, geometry, output / "bi" / args.release, release=args.release)


def hourly_extensions(args, output, cache):
    weather = output / "weather" / args.release
    bi = output / "bi" / args.release
    if args.synthetic:
        build_weather(weather, THROUGH, synthetic=True)
    else:
        if not (weather / "forchheim_ghi_manifest.json").is_file():
            weather_cache = cache / "weather"
            old_weather = args.source_data.resolve() / "weather" / args.source_release / "raw"
            seed_archive(old_weather, weather_cache / "raw", "sarah3_*-12-31.json")
            build_weather(weather_cache, THROUGH, require_complete=True)
            shutil.copytree(weather_cache, weather)
        source = read_json(output / "history/source_manifest.json")
        recovery = source.get("price_recovery")
        if recovery:
            manifest = read_json(bi / "bi_manifest.json")
            manifest["price_explorer"] = {"delivery_through": THROUGH.isoformat(), "recovery": recovery}
            write_json(bi / "bi_manifest.json", manifest)
    build_from_market(output / "history/smard.duckdb", bi, weather,
                      output / "price-drivers" / args.release, THROUGH, synthetic=args.synthetic)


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


def check_market(quality):
    intervals = {str(minutes): count for minutes, count in quality["modeled_intervals"].items()}
    require(intervals == EXPECTED and quality["end_local_exclusive"] == str(CLOSE),
            "Incorrect 2026 market coverage")
    annual = {(row["market_year"], row["resolution_minutes"]): row for row in quality["annual"]}
    for key, hours in {(2025, 60): 8760, (2026, 60): 8760, (2025, 15): 8836, (2026, 15): 35040}.items():
        row = annual.get(key, {})
        require(row.get("expected_intervals") == row.get("priced_intervals") == hours,
                f"Incomplete SMARD priced intervals for {key[0]} at {key[1]} minutes")
    return annual


def verify_release(root, status):
    manifest = read_json(root / "year_close_manifest.json")
    require(manifest["data_status"] == status and manifest["market_intervals"] == EXPECTED
            and manifest["hourly_extensions_through"] == THROUGH.isoformat(),
            "Use the verified 2026 annual release of the same data type")
    version = manifest["release"]
    scope = manifest.get("release_scope", "full")
    require(scope in {"quarterly_baseline", "full"}, "Unrecognized annual release scope")
    hashes = manifest["sha256"]
    needed = ["history/smard.duckdb", "history/quality_summary.json", "findings_2025_2026.md",
              f"weather/{version}/forchheim_ghi_hourly.csv", f"weather/{version}/forchheim_ghi_manifest.json"]
    if scope == "full":
        needed += [f"{module}/{version}/source_manifest.json" for module in ("bankability", "procurement")]
    require(all(path in hashes for path in needed), "Missing checksums in the annual release")
    for relative, expected in hashes.items():
        require(digest(root / relative) == expected, f"Archived output changed: {relative}")
    check_market(read_json(root / "history/quality_summary.json"))
    return manifest


def baseline_prices(output, market, release, synthetic):
    bi = output / "bi" / release
    bi.mkdir(parents=True)
    with duckdb.connect(str(market), read_only=True) as db:
        export_price_intervals(db, bi)
    write_json(bi / "bi_manifest.json", {
        "release": release, "data_status": "synthetic" if synthetic else "historical",
        "sha256": {file.name: digest(file) for file in sorted(bi.iterdir())},
    })


def findings(output, release, synthetic, baseline_only=False):
    market_quality_path = output / "history/quality_summary.json"
    bi = output / "bi" / release
    battery = output / "bankability" / release
    procurement = output / "procurement" / release
    market_quality = read_json(market_quality_path)
    bi_manifest = read_json(bi / "bi_manifest.json")
    weather_dir = output / "weather" / release
    drivers_dir = output / "price-drivers" / release
    weather_path = weather_dir / "forchheim_ghi_manifest.json"
    drivers_path = drivers_dir / "price_driver_manifest.json"
    weather = read_json(weather_path)
    drivers = read_json(drivers_path)
    driver_counts = {str(row["delivery_year"]): row for row in drivers["coverage"]}
    status = "synthetic" if synthetic else "historical"
    year_ends = ["2025-12-31", THROUGH.isoformat()]
    require(weather["data_status"] == ("synthetic" if synthetic else "historical_satellite_estimate")
            and weather["delivery_through"] == THROUGH.isoformat()
            and [r["through_delivery_date"] for r in weather["exports"]] == year_ends
            and all(r["expected_hours"] == r["observed_hours"] == 8760 for r in weather["exports"]),
            "Forchheim weather requires both full calendar years")
    require(drivers["data_status"] == status and drivers["delivery_through"] == THROUGH.isoformat()
            and drivers["prior_through"] == year_ends[0] and set(driver_counts) == {"2025", "2026"}
            and all(row["expected_hours"] == row["price_hours"] == row["ghi_hours"] == 8760
                    for row in driver_counts.values()), "Price drivers require both full calendar years")
    require(bi_manifest["release"] == release and bi_manifest["data_status"] == status, "Release provenance mismatch")
    annual = check_market(market_quality)
    market = {str(year): annual[year, 60] for year in (2025, 2026)}
    require(all(driver_counts[year]["negative_hours"] == market[year]["negative_hours"] for year in market),
            "Price drivers do not reconcile to annual negative-price hours")

    def pairs(title, rows, key, digits=2):
        return "| " + " | ".join([title, *(f"{float(rows[year][key]):,.{digits}f}" for year in ("2025", "2026"))]) + " |"

    lines = [
        "### 2026 full-year results vs 2025",
        "",
        "**Synthetic rehearsal.** These figures use generated inputs." if synthetic else
        ("Market and Forchheim results use two complete calendar years."
         if baseline_only else "The 2026 results use the same hourly basis and model rules as 2025. "
         "The 2023 calibration and 2024–2025 evaluation remain separate."),
        "",
        "| Metric | 2025 | 2026 |",
        "| --- | ---: | ---: |",
        pairs("Mean day-ahead price, €/MWh", market, "mean_eur_mwh"),
        pairs("German PV capture-price proxy, €/MWh", market, "pv_capture_eur_mwh"),
        pairs("Negative-price hours, hourly series", market, "negative_hours", 0),
        pairs("Negative-price hours with Forchheim irradiance ≥ 300 W/m²",
              driver_counts, "negative_and_ghi_ge_300_hours", 0),
        pairs("Mean German residual load, GW", driver_counts, "mean_residual_gw"),
    ]
    grid = None
    if not baseline_only:
        bank_quality = read_json(battery / "quality.json")
        procurement_quality = read_json(procurement / "quality.json")
        require(bank_quality["intervals"] == bank_quality["distinct_intervals"] == 2 * EXPECTED["60"],
                "Incorrect battery interval coverage")
        require(procurement_quality["days_with_all_three_scenarios"] == 1826
                and procurement_quality["max_daily_demand_delta_mwh"] < 1e-8, "Procurement daily parity failed")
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

        for row in bank.values():
            row["incremental_capex_ceiling_eur"] = max(0, float(row["delta_operating_eur"])) / factor

        lines += [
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
    delta_hours = market["2026"]["negative_hours"] - market["2025"]["negative_hours"]
    delta_price = market["2026"]["mean_eur_mwh"] - market["2025"]["mean_eur_mwh"]
    lines += ["", f"From 2025 to 2026, negative hours changed by **{delta_hours:+,.0f} h** "
              f"and mean hourly day-ahead price changed by **{delta_price:+,.2f} €/MWh**."]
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
    manifest_files = [
        draft, market_quality_path, output / "history/smard.duckdb", bi / "bi_manifest.json",
        bi / "day_ahead_intervals.csv", bi / "day_ahead_intervals.parquet",
        weather_path, weather_dir / "forchheim_ghi_hourly.csv", drivers_path,
        *(drivers_dir / name for name in drivers["sha256"]),
        *(weather_dir / row["file"] for row in weather["exports"] if "file" in row),
    ]
    if not baseline_only:
        manifest_files += [battery / "source_manifest.json", procurement / "source_manifest.json"]
    source_manifest = output / "history/source_manifest.json"
    if source_manifest.is_file():
        manifest_files.append(source_manifest)
        recovery = read_json(source_manifest).get("price_recovery")
        if recovery:
            manifest_files.append(output / "history" / "source_csv" / recovery["source_file"])
    (output / "year_close_manifest.json").write_text(json.dumps({
        "release": release, "data_status": bi_manifest["data_status"], "market_intervals": EXPECTED,
        "release_scope": "quarterly_baseline" if baseline_only else "full",
        "mastr_snapshot": bi_manifest.get("mastr_snapshot"),
        "redispatch_summaries_through": bi_manifest.get("redispatch_smard_through_month"),
        "redispatch_operator_through": bi_manifest.get("redispatch_tso_through"), "curtailment_comparison": grid,
        "hourly_extensions_through": THROUGH.isoformat(),
        "forchheim_weather_hours": {row["from_delivery_date"][:4]: row["observed_hours"]
                                    for row in weather["exports"]},
        "price_driver_hours": {year: row["expected_hours"] for year, row in driver_counts.items()},
        "sha256": {path.relative_to(output).as_posix(): digest(path) for path in manifest_files},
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
            if args.quarterly_baseline_only:
                if args.synthetic:
                    from build_fixture import fixture_market

                    staged.mkdir()
                    market = fixture_market(staged, through_year=2026)
                else:
                    market = historical_market(args, staged, cache)
                baseline_prices(staged, market, args.release, args.synthetic)
            elif args.synthetic:
                run("scripts/build_fixture.py", "--output", staged, "--through-year", 2026, "--release", args.release)
            else:
                historical_release(args, staged, cache)
            hourly_extensions(args, staged, cache)
            findings(staged, args.release, args.synthetic, args.quarterly_baseline_only)
            require(not output.exists(), f"{output} appeared while building. Choose another destination.")
            staged.rename(output)
    finally:
        lock.unlink()
    print(f"2026 close and reviewable findings saved to {output}")


def apply_findings(args):
    root = args.release_root.resolve()
    raw = read_json(root / "year_close_manifest.json")
    require(raw["data_status"] == "historical", "Synthetic findings cannot replace the published historical section")
    manifest = verify_release(root, "historical")
    require(manifest.get("release_scope", "full") == "full", "Use the full annual draft for the shared annual findings")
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
    close.add_argument("--refresh-smard", action="store_true", help="Refresh only the 2026 SMARD CSVs on retry")
    baseline = close.add_mutually_exclusive_group()
    baseline.add_argument("--quarterly-baseline-only", action="store_true",
                          help="Build historical market, Forchheim and Price drivers without financial scenarios")
    baseline.add_argument("--quarterly-baseline", type=Path,
                          help="Reuse a verified market and Forchheim release in the full historical build")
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

