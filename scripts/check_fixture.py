"""Verify the synthetic release and exercise the app without a web server."""

import argparse
import csv
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import duckdb
import pandas as pd
from streamlit.testing.v1 import AppTest

from export_cloud_annual import compact_market
from export_cloud_fixture import synthetic_drivers, synthetic_weather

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


def check_price_explorer(app, district=None):
    app.segmented_control(key="section").set_value("Day & week prices").run()
    if district:
        assert app.selectbox(key="price_district").value == district
    app.date_input(key="price_date").set_value(date(2025, 10, 26)).run()
    check(app, {"Priced delivery time": "25 / 25 h", "Value difference": "+0.95 €"})
    app.radio(key="price_resolution").set_value("Native 15-minute").run()
    check(app, {"Priced delivery time": "25 / 25 h"})
    app.date_input(key="price_date").set_value(date(2025, 9, 29)).run()
    check(app, {"Priced delivery time": "0 / 24 h", "Negative-price time": "—"})
    app.radio(key="price_period").set_value("Week").run()
    check(app, {"Priced delivery time": "120 / 168 h"})
    app.button(key="price_open_day").click().run()
    check(app, {"Priced delivery time": "24 / 24 h"})
    assert app.date_input(key="price_date").value == date(2025, 10, 1)


def check_cloud(fixture_bi, year_close_root=None, quarter_root=None):
    data = ROOT / "data/demo"
    bi = data / "bi" / RELEASE
    manifest = load(bi / "bi_manifest.json")
    assert manifest["data_status"] == "synthetic"
    assert manifest["geography"]["source"] == "BKG VG250"
    for file, sha256 in manifest["sha256"].items():
        assert digest(data / file) == sha256, file
    prices = many(bi / "day_ahead_intervals.csv")
    start_2026_utc = "2025-12-31 23:00:00"
    assert [row for row in prices if row["start_utc"] < start_2026_utc] == many(fixture_bi / "day_ahead_intervals.csv")
    for minutes, expected in (("60", 8760), ("15", 35040)):
        starts = [row["start_utc"] for row in prices if row["resolution_minutes"] == minutes
                  and row["start_utc"] >= start_2026_utc and row["price_eur_mwh"]]
        assert len(starts) == len(set(starts)) == expected
    if year_close_root:
        release = load(year_close_root / "year_close_manifest.json")["release"]
        assert prices == many(year_close_root / "bi" / release / "day_ahead_intervals.csv")
    expected_weather = synthetic_weather((bi / "day_ahead_intervals.csv").read_bytes())
    for path, content in expected_weather.items():
        assert (data / path).read_bytes() == content, path
        assert path.as_posix() in manifest["sha256"]
    weather = data / "weather" / RELEASE
    weather_manifest = load(weather / "forchheim_ghi_manifest.json")
    assert weather_manifest["data_status"] == "synthetic"
    assert weather_manifest["delivery_through"] == "2026-12-31"
    rows = many(weather / "forchheim_ghi_hourly.csv")
    assert len(rows) == weather_manifest["hours"] == 17520
    assert len({row["start_utc"] for row in rows}) == 17520
    assert all(0 <= float(row["ghi_wm2"]) <= 1400 for row in rows)

    drivers = data / "price-drivers" / RELEASE
    driver_manifest = load(drivers / "price_driver_manifest.json")
    assert driver_manifest["data_status"] == "synthetic"
    assert (driver_manifest["prior_from"], driver_manifest["prior_through"]) == ("2025-01-01", "2025-12-31")
    assert (driver_manifest["current_from"], driver_manifest["delivery_through"]) == ("2026-01-01", "2026-12-31")
    for name in (*driver_manifest["sha256"], "price_driver_manifest.json"):
        assert (drivers / name).relative_to(data).as_posix() in manifest["sha256"]
    driver_hours = many(drivers / "price_driver_hours.csv")
    assert len(driver_hours) == len({row["start_utc"] for row in driver_hours}) == 17520
    driver_groups = many(drivers / "price_driver_groups.csv")
    assert len(driver_groups) == 64
    for metrics in driver_manifest["coverage"]:
        year = str(metrics["delivery_year"])
        grouped = [row for row in driver_groups if row["delivery_year"] == year
                   and row["clock_window"] == "All hours" and row["solar_proxy"] == "German PV"]
        assert sum(int(row["hours"]) for row in grouped) == 8760
        assert sum(int(row["negative_hours"]) for row in grouped) == metrics["negative_hours"]
    if year_close_root:
        regenerated = synthetic_drivers((bi / "day_ahead_intervals.csv").read_bytes(),
                                        (weather / "forchheim_ghi_hourly.csv").read_bytes(),
                                        year_close_root / "history/smard.duckdb")
        for path, content in regenerated.items():
            assert (data / path).read_bytes() == content, path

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
    check_price_explorer(app, district="09474")
    assert app.date_input(key="price_date").max == date(2026, 12, 31)
    assert any("Synthetic coverage through: 31 Dec 2026" in item.value for item in app.caption)
    assert not any("SMARD CSV gap" in item.value for item in app.caption)
    app.radio(key="price_period").set_value("Heatmap").run()
    app.date_input(key="price_date").set_value(date(2026, 10, 25)).run()
    check(app, {"Priced delivery time": "745 / 745 h"})
    assert len(app.get("vega_lite_chart")) == 1
    assert list(app.dataframe[0].value["Priced hours"]) == [2209.0, 2209.0]
    app.radio(key="price_resolution").set_value("Hourly").run()
    app.date_input(key="price_date").set_value(date(2026, 3, 29)).run()
    check(app, {"Priced delivery time": "743 / 743 h"})
    assert list(app.dataframe[0].value["Priced hours"]) == [8760.0, 8760.0]
    app.radio(key="price_period").set_value("Solar overlap").run()
    check(app, {})
    assert app.date_input(key="solar_date").max == date(2026, 12, 31)
    assert any("Synthetic demonstration irradiance" in item.value for item in app.caption)
    assert any("Prices and irradiance in this view are synthetic" in item.value for item in app.caption)
    assert list(app.dataframe[0].value["Paired hours"]) == [8760, 8760]
    assert all(app.dataframe[0].value["Negative hours ≥ 300 W/m²"] > 0)
    app.date_input(key="solar_date").set_value(date(2026, 10, 25)).run()
    check(app, {"Paired delivery hours": "745 / 745"})
    assert len(app.get("vega_lite_chart")) == 1
    app.date_input(key="solar_date").set_value(date(2026, 3, 29)).run()
    check(app, {"Paired delivery hours": "743 / 743"})
    app.radio(key="price_period").set_value("Price drivers").run()
    check(app, {})
    assert app.date_input(key="driver_date").max == date(2026, 12, 31)
    assert any("Price, generation, grid load and irradiance in this view are synthetic" in item.value
               for item in app.caption)
    charts = app.get("vega_lite_chart")
    assert len(charts) == 3
    assert "Residual load (GW)" in charts[1].proto.spec
    assert "Local hour (Europe/Berlin)" in charts[2].proto.spec
    calendar = app.dataframe[0].value.set_index("Delivery period")
    assert len(calendar) == 288
    for year in (2025, 2026):
        assert calendar[f"{year} negative / priced h"].str.split("/").str[1].astype(int).sum() == 8760
        assert calendar.loc["Oct · 02:00", f"{year} negative / priced h"].endswith("/32")
    app.radio(key="driver_calendar_metric").set_value("Mean residual load").run()
    check(app, {})
    assert "mean_residual_gw_change" in app.get("vega_lite_chart")[2].proto.spec
    app.radio(key="driver_calendar_breakdown").set_value("Month").run()
    assert len(app.dataframe[0].value) == 12
    app.radio(key="driver_calendar_breakdown").set_value("Hour of day").run()
    check(app, {})
    assert len(app.dataframe[0].value) == 24
    app.radio(key="driver_calendar_breakdown").set_value("Month × hour").run()
    headlines = [item.value for item in app.markdown if "Highest negative-price share." in item.value]
    assert len(headlines) == 1 and "26/486" in headlines[0] and "30/490" in headlines[0]
    app.radio[1].set_value("Forchheim irradiance").run()
    assert [item.value for item in app.markdown if "Highest negative-price share." in item.value] == headlines
    app.radio[2].set_value("12:00–18:00").run()
    assert any("Delivery hours: 12:00–18:00" in item.value for item in app.caption)
    assert [item.value for item in app.markdown if "Highest negative-price share." in item.value] != headlines
    assert len(app.dataframe[0].value) == 72
    app.date_input(key="driver_date").set_value(date(2026, 10, 25)).run()
    check(app, {})
    detail = app.dataframe[1].value
    assert len(detail) == 25
    assert {"02:00 CEST", "02:00 CET"}.issubset(set(detail["Local delivery"]))
    assert {"Onshore wind (GW)", "Offshore wind (GW)", "Grid load (GW)", "Residual load (GW)"}.issubset(detail.columns)
    expected_load = detail["Grid load (GW)"] - detail["PV (GW)"] - detail["Total wind (GW)"]
    assert (detail["Residual load (GW)"] - expected_load).abs().le(0.002).all()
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
    module = sys.modules["price_explorer"]
    original = module.render_price_explorer

    def stale_view(*args, **kwargs):
        raise AssertionError("A stale Cloud import should be reloaded before the demo renders")

    module.render_price_explorer = stale_view
    try:
        cloud = AppTest.from_file(str(ROOT / "streamlit_app/cloud.py"), default_timeout=45)
        cloud.query_params["section"] = "Day & week prices"
        cloud.query_params["price_period"] = "Price drivers"
        cloud.run()
        check(cloud, {})
        assert cloud.radio(key="price_period").value == "Price drivers"
        assert any(item.value == "Residual load and negative prices" for item in cloud.subheader)
        assert any(item.value == "Monthly and hourly changes" for item in cloud.subheader)
        quarterly = AppTest.from_file(str(ROOT / "streamlit_app/cloud.py"), default_timeout=45)
        quarterly.query_params["section"] = "Quarterly updates"
        quarterly.run()
        check_quarter_view(quarterly)
        annual = AppTest.from_file(str(ROOT / "streamlit_app/cloud.py"), default_timeout=45)
        annual.query_params["section"] = "2026 vs 2025"
        annual.run()
        check_annual_view(annual)
        check_observed_view(annual)
    finally:
        if module.render_price_explorer is stale_view:
            module.render_price_explorer = original

    if quarter_root:
        check_cloud_quarter(data / "quarterly/2027-Q1", quarter_root)
    if year_close_root:
        check_cloud_annual(data / "annual/2026-vs-2025", year_close_root)
    print("Cloud fixture verified: 96 BKG districts, solar overlap, price drivers and all eight app views.")


def check_quarter_view(app):
    check(app, {})
    assert any("Synthetic demonstration" in notice.value for notice in app.info)
    assert "Q1 2027 vs Q1 2026" in [title.value for title in app.subheader]
    summary = app.dataframe[0].value.set_index("Metric")
    assert summary.loc["Priced delivery time (h)", ["2026", "2027"]].tolist() == [2159, 2159]
    assert summary.loc["Negative-price time (h)", ["2026", "2027"]].tolist() == [0, 6]
    assert summary.loc["Negative price and irradiance ≥300 W/m² (h)", ["2026", "2027"]].tolist() == [0, 5]
    charts = app.get("vega_lite_chart")
    assert len(charts) == 3 and "negative_share_pct_change" in charts[2].proto.spec
    assert "ghi_wm2" in charts[1].proto.spec
    assert len(app.dataframe[1].value) == 72
    assert any("Feb · 11:00" in item.value and "+3.57" in item.value for item in app.caption)
    app.radio(key="quarter_daily_metric").set_value("German residual load").run()
    app.radio(key="quarter_heatmap_metric").set_value("Mean residual load").run()
    check(app, {})
    charts = app.get("vega_lite_chart")
    assert "residual_gw" in charts[1].proto.spec and "mean_residual_gw_change" in charts[2].proto.spec


def check_annual_view(app):
    check(app, {})
    assert app.segmented_control(key="section").value == "2026 vs 2025"
    assert any("Synthetic demonstration" in notice.value for notice in app.info)
    assert any("8,760 hourly prices per year" in item.value for item in app.caption)
    findings = "\n".join(item.value for item in app.markdown)
    assert "| Negative-price hours, hourly series | 51 | 42 |" in findings
    assert "Battery operating uplift" in findings and "PPA parity versus spot" in findings
    charts = [chart for chart in app.get("vega_lite_chart") if "market_month" in chart.proto.spec]
    assert len(charts) == 1 and "negative_hours" in charts[0].proto.spec


def check_observed_view(app):
    public = ROOT / "data/demo/observed/2026-vs-2025"
    assert {file.relative_to(public).as_posix() for file in public.rglob("*") if file.is_file()} == {"monthly_summary.json"}
    snapshot = load(public / "monthly_summary.json")
    assert set(snapshot) == {"data_status", "bidding_zone", "time_zone", "through", "rows", "recovery_note"}
    assert snapshot["data_status"] == "historical" and snapshot["through"] == "2026-11-30"
    columns = ("month_order", "month", "expected_hours", "direct_2025", "negative_2025",
               "direct_2026", "recovered_2026", "verified_2026", "negative_2026", "negative_delta")
    expected = [
        (1, "January", 744, 744, 14, 744, 0, 744, 2, -12),
        (2, "February", 672, 672, 0, 672, 0, 672, 7, 7),
        (3, "March", 743, 743, 30, 743, 0, 743, 33, 3),
        (4, "April", 720, 720, 75, 720, 0, 720, 123, 48),
        (5, "May", 744, 744, 129, 744, 0, 744, 77, -52),
        (6, "June", 720, 720, 141, 720, 0, 720, 49, -92),
        (7, "July", 744, 744, 12, 744, 0, 744, 79, 67),
        (8, "August", 744, 744, 64, 744, 0, 744, 54, -10),
        (9, "September", 720, 720, 60, 720, 0, 720, 38, -22),
        (10, "October", 745, 745, 48, 745, 0, 745, 2, -46),
        (11, "November", 720, 720, 0, 696, 24, 720, 0, 0),
    ]
    assert len(snapshot["rows"]) == 11 and all(set(row) == set(columns) for row in snapshot["rows"])
    assert [tuple(row[key] for key in columns) for row in snapshot["rows"]] == expected
    assert any("Observed SMARD prices · January–November" in title.value for title in app.subheader)
    assert len(app.dataframe) == 1
    assert list(app.dataframe[0].value.itertuples(index=False, name=None)) == [row[1:] for row in expected]
    assert any("24 hours recovered" in notice.value and snapshot["recovery_note"] in notice.value for notice in app.info)
    charts = [chart for chart in app.get("vega_lite_chart") if "market_month" not in chart.proto.spec]
    assert len(charts) == 1 and "negative_hours" in charts[0].proto.spec
    print("Cloud historical SMARD block verified: eleven aggregate rows only and 24 hours recovered through Fraunhofer.")


def check_cloud_annual(public, built):
    manifest = load(public / "year_close_manifest.json")
    assert manifest["data_status"] == "synthetic" and manifest["release_scope"] == "full"
    for path, sha256 in manifest["sha256"].items():
        assert digest(public / path) == sha256, path
    assert {path.relative_to(public).as_posix() for path in public.rglob("*") if path.is_file()} == {
        "year_close_manifest.json", "findings_2025_2026.md", "history/quality_summary.json",
        f"bi/{manifest['release']}/bi_manifest.json",
    }
    market = "history/quality_summary.json"
    assert load(public / market) == compact_market(load(built / market))
    draft = "findings_2025_2026.md"
    assert (public / draft).read_text(encoding="utf-8") == (built / draft).read_text(encoding="utf-8")
    print("Cloud 2026 vs 2025 draft and 24 monthly chart rows match the full synthetic build.")


def check_cloud_quarter(public, built):
    manifest = load(public / "quarter_manifest.json")
    assert manifest["data_status"] == "synthetic" and manifest["quarter"] == 1
    assert manifest["matched_driver_hours"] == {"2026": 2159, "2027": 2159}
    for path, sha256 in manifest["sha256"].items():
        assert digest(public / path) == sha256, path
    assert not (public / "history").exists()
    for field in ("from", "to_exclusive", "baseline_from", "baseline_to_exclusive", "time_zone"):
        assert manifest[field] == load(built / "quarter_manifest.json")[field]
    days = pd.read_csv(public / "price-drivers/quarterly_daily.csv")
    hours = pd.read_csv(built / "price-drivers/price_driver_hours.csv")
    hours["residual_gw"] = hours.demand_gw - hours.pv_gw - hours.wind_gw
    expected = hours.groupby(["delivery_year", "delivery_date"], as_index=False)[["ghi_wm2", "residual_gw"]].mean()
    assert len(days) == 180
    pd.testing.assert_frame_equal(days, expected, check_exact=False, rtol=0, atol=1e-8)
    calendar = "price-drivers/price_driver_month_hour.csv"
    pd.testing.assert_frame_equal(pd.read_csv(public / calendar), pd.read_csv(built / calendar),
                                  check_exact=False, rtol=0, atol=1e-8)
    driver_manifest = "price-drivers/price_driver_manifest.json"
    published_drivers = load(public / driver_manifest)
    assert published_drivers["data_status"] == "synthetic"
    pd.testing.assert_frame_equal(pd.DataFrame(published_drivers["coverage"]),
                                  pd.DataFrame(load(built / driver_manifest)["coverage"]),
                                  check_exact=False, rtol=0, atol=1e-8)
    print("Cloud quarterly daily profiles, coverage and 72 heatmap cells match the full synthetic build.")


def check_quarter_layers(baseline, version, quarter, manifest):
    assert manifest["matched_driver_hours"] == {"2026": 2159, "2027": 2159}
    for path, sha256 in manifest["sha256"].items():
        assert digest(quarter / path) == sha256, path
    weather = quarter / "weather/forchheim_ghi_hourly.csv"
    prior_weather = baseline / "weather" / version / weather.name
    assert manifest["baseline_weather_sha256"] == digest(prior_weather)
    market = quarter / "history/smard.duckdb"
    drivers = quarter / "price-drivers"
    coverage = load(drivers / "price_driver_manifest.json")["coverage"]
    assert [(row["delivery_year"], row["price_hours"], row["ghi_hours"]) for row in coverage] == [
        (2026, 2159, 2159), (2027, 2159, 2159),
    ]
    with duckdb.connect() as db:
        for alias, file in (("earlier", baseline / "history/smard.duckdb"), ("later", market)):
            path = file.as_posix().replace("'", "''")
            db.execute(f"ATTACH '{path}' AS {alias} (READ_ONLY)")
        db.read_parquet(str(drivers / "price_driver_hours.parquet")).create_view("drivers")
        db.read_csv(str(weather)).create_view("weather")
        db.read_csv(str(prior_weather)).create_view("baseline_weather")
        actual = db.execute("""
            WITH prior AS (
                SELECT start_utc, price_eur_mwh, pv_mwh, wind_onshore_mwh, wind_offshore_mwh, net_load_mwh
                FROM earlier.market.mart_market_hour WHERE market_date >= DATE '2026-01-01'
                    AND market_date < DATE '2026-04-01'
            ), expected AS (
                SELECT * FROM prior UNION ALL
                SELECT start_utc, price_eur_mwh, pv_mwh, wind_onshore_mwh, wind_offshore_mwh, net_load_mwh
                FROM later.market.mart_market_hour
            )
            SELECT d.delivery_year, count(*), count(DISTINCT d.start_utc),
                   count_if(d.price_eur_mwh < 0), count_if(d.price_eur_mwh < 0 AND d.ghi_wm2 >= 300),
                   count_if(d.price_eur_mwh IS DISTINCT FROM e.price_eur_mwh
                         OR d.ghi_wm2 IS DISTINCT FROM w.ghi_wm2
                         OR (d.delivery_year = 2026 AND d.ghi_wm2 IS DISTINCT FROM bw.ghi_wm2)
                         OR abs(d.pv_gw * 1000 - e.pv_mwh) > 1e-8
                         OR abs(d.wind_gw * 1000 - e.wind_onshore_mwh - e.wind_offshore_mwh) > 1e-8
                         OR abs(d.demand_gw * 1000 - e.net_load_mwh) > 1e-8)
            FROM drivers d LEFT JOIN expected e ON d.start_utc = e.start_utc
            LEFT JOIN weather w ON d.start_utc AT TIME ZONE 'UTC' = w.start_utc::TIMESTAMPTZ
            LEFT JOIN baseline_weather bw ON d.start_utc AT TIME ZONE 'UTC' = bw.start_utc::TIMESTAMPTZ
            GROUP BY 1 ORDER BY 1
        """).fetchall()
        assert actual == [(r["delivery_year"], 2159, 2159, r["negative_hours"],
                           r["negative_and_ghi_ge_300_hours"], 0) for r in coverage]
        assert db.execute("""
            SELECT delivery_date, count(*) FROM drivers WHERE
                delivery_date IN (DATE '2026-03-29', DATE '2027-03-28')
            GROUP BY 1 ORDER BY 1
        """).fetchall() == [(date(2026, 3, 29), 23), (date(2027, 3, 28), 23)]
    calendar = many(drivers / "price_driver_month_hour.csv")
    assert len({(row["delivery_month"], row["delivery_hour"]) for row in calendar}) == len(calendar) == 72
    for year in (2026, 2027):
        assert sum(int(row[f"priced_hours_{year}"]) for row in calendar) == 2159
        assert sum(int(row[f"negative_hours_{year}"]) for row in calendar) == actual[year - 2026][3]
        assert next(row for row in calendar if (row["delivery_month"], row["delivery_hour"]) == ("3", "2"))[
            f"priced_hours_{year}"] == "30"
    print("Q1 2026–2027 hourly market, Forchheim, Price drivers, month-hour and spring DST verified.")


def check_year_close(baseline, root, quarter, quarter_baseline):
    manifest = load(root / "year_close_manifest.json")
    version = manifest["release"]
    assert manifest["data_status"] == "synthetic"
    assert manifest["market_intervals"] == {"60": 43824, "15": 43876}
    for path, sha256 in manifest["sha256"].items():
        assert digest(root / path) == sha256, path
    with patch.dict(os.environ, {"BAVARIA_ANNUAL_ROOT": str(root)}):
        annual = AppTest.from_file(str(ROOT / "streamlit_app/app.py"), default_timeout=45)
        annual.query_params["section"] = "2026 vs 2025"
        annual.run()
        check_annual_view(annual)

    coverage = {"2025": 8760, "2026": 8760}
    assert manifest["hourly_extensions_through"] == "2026-12-31"
    assert manifest["forchheim_weather_hours"] == manifest["price_driver_hours"] == coverage
    weather = root / "weather" / version / "forchheim_ghi_hourly.csv"
    drivers = root / "price-drivers" / version / "price_driver_hours.parquet"
    prices = root / "bi" / version / "day_ahead_intervals.parquet"
    for artifact in (weather, drivers, prices):
        assert artifact.relative_to(root).as_posix() in manifest["sha256"]
    assert "Synthetic rehearsal" in (root / "findings_2025_2026.md").read_text(encoding="utf-8")

    driver_manifest = load(drivers.with_name("price_driver_manifest.json"))
    assert driver_manifest["data_status"] == "synthetic"
    with duckdb.connect() as db:
        hourly = db.execute("""
            SELECT delivery_year, count(*), count(DISTINCT h.start_utc),
                   count_if(h.price_eur_mwh < 0),
                   count_if(h.price_eur_mwh < 0 AND h.ghi_wm2 >= 300),
                   count_if(h.price_eur_mwh IS NULL OR h.ghi_wm2 IS NULL
                            OR h.price_eur_mwh IS DISTINCT FROM p.price_eur_mwh
                            OR h.ghi_wm2 IS DISTINCT FROM w.ghi_wm2)
            FROM read_parquet(?) h
            LEFT JOIN read_parquet(?) p ON h.start_utc = p.start_utc AND p.resolution_minutes = 60
            LEFT JOIN read_csv_auto(?) w ON h.start_utc AT TIME ZONE 'UTC' = w.start_utc::TIMESTAMPTZ
            GROUP BY 1 ORDER BY 1
        """, [str(drivers), str(prices), str(weather)]).fetchall()
    assert hourly == [(2025, 8760, 8760, 51, 42, 0), (2026, 8760, 8760, 42, 36, 0)], hourly
    assert [(row["negative_hours"], row["negative_and_ghi_ge_300_hours"])
            for row in driver_manifest["coverage"]] == [row[3:5] for row in hourly]

    bank = "annual_comparison.csv"
    previous = {r["market_year"]: r for r in many(baseline / "bankability" / RELEASE / bank)}
    current = {r["market_year"]: r for r in many(root / "bankability" / version / bank)}
    assert current["2026"]["year_role"] == "holdout"
    for year, row in previous.items():
        assert row["year_role"] == current[year]["year_role"]
        for field in ("delta_operating_eur", "delta_after_capital_recovery_eur"):
            assert abs(float(row[field]) - float(current[year][field])) < 1e-6, (year, field)
    procurement = "period_comparison.csv"
    prev_proc = {r["scenario"]: r for r in many(baseline / "procurement" / RELEASE / procurement)
                 if r["period_id"] == "2024–2025"}
    current_proc = many(root / "procurement" / version / procurement)
    for row in current_proc:
        if row["period_id"] == "2024–2025":
            reference = prev_proc[row["scenario"]]
            for field in ("comparison_cost_eur", "p95_daily_comparison_eur"):
                assert abs(float(row[field]) - float(reference[field])) < 1e-6, field
    latest = [row for row in current_proc if row["period_id"] == "2025–2026"]
    assert len(latest) == 3 and {row["days"] for row in latest} == {"730"}

    os.environ["BAVARIA_DATA_ROOT"] = str(root)
    os.environ["BAVARIA_RELEASE"] = version
    app = AppTest.from_file(str(ROOT / "streamlit_app/app.py"), default_timeout=45).run()
    app.segmented_control(key="section").set_value("Market").run()
    check(app, {})
    assert "2026-12" in app.select_slider(key="market_range").options
    app.segmented_control(key="section").set_value("Battery economics").run()
    check(app, {})
    assert app.selectbox[0].value == "2025–2026 · comparison"
    app.selectbox[0].set_value("2026 · holdout").run()
    check(app, {})
    app.segmented_control(key="section").set_value("Procurement").run()
    check(app, {"Days compared": "730"})
    app.selectbox[0].set_value("2026").run()
    check(app, {"Days compared": "365"})

    app.segmented_control(key="section").set_value("Day & week prices").run()
    app.radio(key="price_period").set_value("Solar overlap").run()
    assert app.date_input(key="solar_date").max == date(2026, 12, 31)
    app.date_input(key="solar_date").set_value(date(2026, 12, 31)).run()
    check(app, {"Paired delivery hours": "744 / 744"})
    assert list(app.dataframe[0].value["Paired hours"]) == [8760, 8760]
    app.radio(key="price_period").set_value("Price drivers").run()
    app.date_input(key="driver_date").set_value(date(2026, 10, 25)).run()
    check(app, {})
    assert len(app.dataframe[0].value) == 288
    assert {"02:00 CEST", "02:00 CET"}.issubset(app.dataframe[1].value["Local delivery"])

    report = load(quarter / "quarter_manifest.json")
    assert report["data_status"] == "synthetic" and report["quarter"] == 1
    assert (report["from"], report["to_exclusive"]) == ("2027-01-01", "2027-04-01")
    assert digest(quarter / "quarter_findings.md") == report["draft_sha256"]
    quarter_version = load(quarter_baseline / "year_close_manifest.json")["release"]
    assert report["baseline_market_sha256"] == digest(quarter_baseline / "history/smard.duckdb")
    check_quarter_layers(quarter_baseline, quarter_version, quarter, report)
    with patch.dict(os.environ, {"BAVARIA_QUARTER_ROOT": str(quarter)}):
        quarterly = AppTest.from_file(str(ROOT / "streamlit_app/app.py"), default_timeout=45)
        quarterly.query_params["section"] = "Quarterly updates"
        quarterly.run()
        check_quarter_view(quarterly)
    market_db = quarter / "history/smard.duckdb"
    with duckdb.connect(str(market_db), read_only=True) as db:
        assert db.execute("SELECT count(*) FROM market.mart_market_hour").fetchone()[0] == 2159
        assert db.execute("SELECT count(*) FROM market.mart_market_quarter").fetchone()[0] == 8636

    for script, option, folder in (("update_year_close.py", "--release-root", root),
                                   ("update_quarter.py", "--quarter-root", quarter)):
        result = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "scripts" / script),
                                 "apply-findings", option, str(folder)], capture_output=True, text=True)
        assert result.returncode == 1 and "Synthetic" in result.stderr, result.stderr
    print("Year close verified: matched hourly prices and Forchheim weather, Price drivers, 2026 holdout and Q1 comparison.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=ROOT / "data/local/fixture")
    parser.add_argument("--year-close-root", type=Path)
    parser.add_argument("--quarter-root", type=Path)
    parser.add_argument("--quarter-baseline-root", type=Path, help="Annual market and weather baseline used for the quarter")
    args = parser.parse_args()
    if bool(args.year_close_root) != bool(args.quarter_root):
        parser.error("Provide both the year-close and quarterly rehearsal directories")
    if args.quarter_baseline_root and not args.year_close_root:
        parser.error("A quarterly baseline requires the year-close and quarterly rehearsal directories")
    data = args.data_root.resolve()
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
    with duckdb.connect() as db:
        counts = db.execute("""
            SELECT resolution_minutes, count(*), count(DISTINCT start_utc), count(price_eur_mwh)
            FROM read_parquet(?) GROUP BY 1 ORDER BY 1
        """, [str(bi / "day_ahead_intervals.parquet")]).fetchall()
    assert counts == [(15, 8836, 8836, 8836), (60, 8760, 8760, 8760)]
    check_price_explorer(app)
    app.segmented_control(key="section").set_value("Bavaria & grid").run()
    check(app, {"Districts": "96"})
    app.selectbox(key="district_All regions").set_value("Sample district 01 (09001)").run()
    check(app, {"Districts": "1", "PV gross": f'{float(district["pv_gross_mwp"]):,.2f} MWp'})
    app.segmented_control(key="section").set_value("Battery economics").run()
    check(app, {})
    assert len(app.metric) == 4 and len(many(bankability / "annual_comparison.csv")) == 4
    app.segmented_control(key="section").set_value("Procurement").run()
    check(app, {"Lowest average cost": f"€{price:,.2f}/MWh", "Days compared": "731"})
    check_cloud(bi, args.year_close_root, args.quarter_root)
    if args.year_close_root:
        quarter_baseline = args.quarter_baseline_root or args.year_close_root
        check_year_close(data, args.year_close_root.resolve(), args.quarter_root.resolve(), quarter_baseline.resolve())
    print("Fixture verified: market, daily and weekly prices, 96 map keys, both scenarios and quarterly updates.")


if __name__ == "__main__":
    main()
