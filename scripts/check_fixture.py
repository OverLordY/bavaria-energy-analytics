"""Verify the synthetic release and exercise the app without a web server."""

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path

import duckdb
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "2026-12-02"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def many(path):
    with path.open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def check(app, expected):
    assert not app.exception and not app.error
    got = {row.label: row.value for row in app.metric}
    for label, value in expected.items():
        assert got.get(label) == value, (label, got.get(label), value)


def check_cloud():
    data = ROOT / "data/demo"
    bi = data / "bi" / RELEASE
    manifest = load(bi / "bi_manifest.json")
    assert manifest["data_status"] == "synthetic"
    assert manifest["geography"]["source"] == "BKG VG250"
    for file, sha256 in manifest["sha256"].items():
        assert digest(data / file) == sha256, file
    districts = many(bi / "districts.csv")
    capacity = many(bi / "installed_capacity.csv")
    additions = many(bi / "capacity_additions.csv")
    features = load(bi / "bavaria_kreise.geojson")["features"]
    keys = {row["kreis_ags"] for row in districts}
    assert len(keys) == len(districts) == len(capacity) == len(features) == 96
    assert keys == {row["kreis_ags"] for row in capacity} == {item["properties"]["kreis_ags"] for item in features}
    assert len({row["regierungsbezirk_name"] for row in districts}) == 7
    assert sum(row["kreis_type"] == "Landkreis" for row in districts) == 71
    assert len(additions) == 480
    assert {row["kreis_ags"] for row in additions} == keys

    os.environ["BAVARIA_DATA_ROOT"] = str(data)
    app = AppTest.from_file(str(ROOT / "streamlit_app/app.py"), default_timeout=45).run()
    check(app, {})
    assert app.segmented_control(key="section").value == "Project findings"
    assert not app.info
    findings = "\n".join(item.value for item in app.markdown)
    assert "## Project findings" in findings
    assert "### What we know about 2026" in findings
    assert "## 2026 year-close checklist" in findings
    app.segmented_control(key="section").set_value("Market").run()
    check(app, {})
    assert "official Bavarian district boundaries" in app.info[0].value
    assert "35,064.00 of 35,064.00" in app.caption[0].value
    app.select_slider(key="market_range").set_range("2024-01", "2024-01").run()
    app.radio[0].set_value("Native 15-minute").run()
    check(app, {})
    assert not app.metric and "No native 15-minute data" in app.warning[0].value
    app.segmented_control(key="section").set_value("Bavaria & grid").run()
    check(app, {"Districts": "96"})
    app.selectbox[0].set_value("Oberfranken").run()
    assert "Lichtenfels (09478)" in app.selectbox(key="district_Oberfranken").options
    app.selectbox(key="district_Oberfranken").set_value("Lichtenfels (09478)").run()
    check(app, {"Districts": "1"})
    for metric in ("Battery energy", "Battery power"):
        app.selectbox[2].set_value(metric).run()
        check(app, {"Districts": "1"})
    app.segmented_control(key="section").set_value("Battery economics").run()
    check(app, {})
    app.segmented_control(key="section").set_value("Procurement").run()
    check(app, {"Days compared": "731"})
    print("Cloud fixture verified: 96 BKG districts, seven regions, coverage, filters and all five app views.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=ROOT / "data/local/fixture")
    data = parser.parse_args().data_root.resolve()
    bi, bankability, procurement = [data / module / RELEASE for module in ("bi", "bankability", "procurement")]
    for directory, name, key in (
        (bi, "bi_manifest.json", "sha256"), (bankability, "source_manifest.json", "output_hashes"),
        (procurement, "source_manifest.json", "output_hashes"),
    ):
        manifest = load(directory / name)
        assert manifest["data_status"] == "synthetic"
        for file, sha256 in manifest[key].items():
            assert digest(directory / file) == sha256, file
    quality = load(data / "history/quality_summary.json")
    assert quality["modeled_intervals"] == {"60": 35064, "15": 8836}
    assert load(bankability / "quality.json")["intervals"] == 70128
    assert load(procurement / "quality.json")["days_with_all_three_scenarios"] == 1461
    assert load(procurement / "quality.json")["max_daily_demand_delta_mwh"] == 0
    with duckdb.connect(str(procurement / "procurement.duckdb"), read_only=True, config={"threads": 1}) as db:
        price = db.execute("""
            SELECT min(sum_cost / sum_mwh) FROM (
                SELECT scenario, sum(comparison_cost_eur) AS sum_cost, sum(demand_mwh) AS sum_mwh
                FROM mart_procurement_day WHERE year_role='evaluation' GROUP BY scenario
            )
        """).fetchone()[0]

    hour = next(r for r in many(bi / "market_hourly.csv") if r["market_month"] == "2025-10-01")
    quarter = next(r for r in many(bi / "market_native_15m.csv") if r["market_month"] == "2025-10-01")
    assert hour["negative_hours"] != quarter["negative_hours"]
    district = next(r for r in many(bi / "installed_capacity.csv") if r["kreis_ags"] == "09001")
    os.environ["BAVARIA_DATA_ROOT"] = str(data)
    app = AppTest.from_file(str(ROOT / "streamlit_app/app.py"), default_timeout=45).run()
    app.segmented_control(key="section").set_value("Market").run()
    assert "Synthetic portfolio data" in app.info[0].value
    app.select_slider(key="market_range").set_range("2025-10", "2025-10").run()
    check(app, {"Negative-price time": f'{float(hour["negative_hours"]):,.2f} h'})
    app.radio[0].set_value("Native 15-minute").run()
    check(app, {"Negative-price time": f'{float(quarter["negative_hours"]):,.2f} h'})
    app.segmented_control(key="section").set_value("Bavaria & grid").run()
    check(app, {"Districts": "96"})
    app.selectbox(key="district_All regions").set_value("Sample district 01 (09001)").run()
    check(app, {"Districts": "1", "PV gross": f'{float(district["pv_gross_mwp"]):,.2f} MWp'})
    app.segmented_control(key="section").set_value("Battery economics").run()
    check(app, {})
    assert len(app.metric) == 4 and len(many(bankability / "annual_comparison.csv")) == 4
    app.segmented_control(key="section").set_value("Procurement").run()
    check(app, {"Lowest average cost": f"€{price:,.2f}/MWh", "Days compared": "731"})
    check_cloud()
    print("Fixture verified: 35,064 hours, 8,836 quarters, 96 map keys, both scenarios and all five app views.")


if __name__ == "__main__":
    main()
