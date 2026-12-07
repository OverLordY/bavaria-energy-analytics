"""Compare live Power BI DAX values, Streamlit calculations and local DuckDB marts."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import duckdb

from data import bankability_metrics, current_release, district_metrics, market_metrics, procurement_metrics


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def query(path, sql, args=None):
    with duckdb.connect(str(path), read_only=True, config={"threads": 1}) as db:
        return db.execute(sql, args or []).fetchone()


MARKET_SQL = """
    SELECT sum(negative_hours), 100*sum(negative_hours)/sum(priced_hours),
           sum(price_time_integral)/sum(priced_hours), sum(pv_revenue_proxy_eur)/sum(priced_pv_mwh)
    FROM market.mart_market_monthly
    WHERE resolution_minutes=? AND market_month BETWEEN ? AND ?
"""


def sql_values(release):
    prices = release.root / "history" / "smard.duckdb"
    entries = {}
    for sql_args, keys in (
        ([60, "2022-01-01", "2025-12-01"], ["negative_hours", "negative_share_pp", "market_average", "market_capture"]),
        ([60, "2025-10-01", "2025-10-01"], ["oct_negative_hours", "oct_negative_share_pp", None, "oct_capture"]),
        ([15, "2025-10-01", "2025-10-01"], ["oct_native_negative_hours", None, None, "oct_native_capture"]),
    ):
        entries.update((key, val) for key, val in zip(keys, query(prices, MARKET_SQL, sql_args)) if key)
    geo = release.path("geo", "bavaria_geo.duckdb")
    entries["district_count"] = query(geo, "SELECT count(DISTINCT kreis_ags) FROM mart_kreis_capacity")[0]
    entries.update(zip(("lichtenfels_pv", "lichtenfels_mw", "lichtenfels_mwh"), query(geo, """
        SELECT pv_gross_mwp, battery_net_mw, battery_usable_mwh
        FROM mart_kreis_capacity WHERE kreis_ags='09478'
    """)))
    entries.update(zip(("battery_operating", "battery_after_capital"), query(release.path("bankability", "bankability.duckdb"), """
        SELECT annual_mean_delta_operating_eur, annual_mean_delta_after_capital_recovery_eur FROM mart_finance_evaluation
    """)))
    procurement = release.path("procurement", "procurement.duckdb")
    entries.update(zip(("ppa_total", "ppa_p95"), query(procurement, """
        SELECT sum(comparison_cost_eur), quantile_cont(comparison_cost_eur, 0.95)
        FROM mart_procurement_day WHERE scenario='ppa' AND year_role='evaluation'
    """)))
    entries["flex_unit_cost"] = query(procurement, """
        SELECT sum(comparison_cost_eur)/sum(demand_mwh)
        FROM mart_procurement_day WHERE scenario='spot_flex' AND year_role='evaluation'
    """)[0]
    entries["bavaria_redispatch_2025"] = query(release.path("redispatch", "redispatch.duckdb"), """
        SELECT sum(published_gwh) FROM smard_official_monthly
        WHERE region='DE-BY' AND direction='decrease' AND category='solar_pv'
          AND starts_with(publication_month,'2025')
    """)[0]
    return entries


def streamlit_values(release):
    market = release.read("bi", "market_hourly.csv")
    native = release.read("bi", "market_native_15m.csv")
    all_hours = market_metrics(market)
    october = market_metrics(market[market.market_month == "2025-10-01"])
    october_native = market_metrics(native[native.market_month == "2025-10-01"])
    districts = release.read("bi", "installed_capacity.csv")
    lichtenfels = district_metrics(districts[districts.kreis_ags == "09478"])
    annual = release.read("bankability", "annual_comparison.csv")
    battery = bankability_metrics(annual[annual.market_year.isin([2024, 2025])])
    procurement = procurement_metrics(release.read("procurement", "period_comparison.csv"), "2024–2025")
    ppa = procurement.loc[procurement.scenario == "ppa"].iloc[0]
    flex = procurement.loc[procurement.scenario == "spot_flex"].iloc[0]
    redispatch = release.read("bi", "bavaria_pv_redispatch.csv")
    return {
        "negative_hours": all_hours["negative_hours"], "negative_share_pp": all_hours["negative_share"] * 100,
        "market_average": all_hours["average_price"], "market_capture": all_hours["capture_price"],
        "oct_negative_hours": october["negative_hours"], "oct_negative_share_pp": october["negative_share"] * 100,
        "oct_capture": october["capture_price"], "oct_native_negative_hours": october_native["negative_hours"],
        "oct_native_capture": october_native["capture_price"], "district_count": district_metrics(districts)["districts"],
        "lichtenfels_pv": lichtenfels["pv_mwp"], "lichtenfels_mw": lichtenfels["battery_mw"],
        "lichtenfels_mwh": lichtenfels["battery_mwh"], "battery_operating": battery["operating_delta"],
        "battery_after_capital": battery["after_capital_delta"], "ppa_total": ppa.comparison_cost_eur,
        "ppa_p95": ppa.p95_daily_comparison_eur, "flex_unit_cost": flex.computed_eur_mwh,
        "bavaria_redispatch_2025": redispatch.loc[redispatch.month_start.str.startswith("2025"), "pv_reduction_gwh"].sum(),
    }


def verify_shared_assets(release, pbip_folder):
    bi = release.read("bi", "bi_manifest.json")
    for module, hashes in (
        ("bi", bi["sha256"]),
        ("bankability", release.read("bankability", "source_manifest.json")["output_hashes"]),
        ("procurement", release.read("procurement", "source_manifest.json")["output_hashes"]),
    ):
        for name, digest in hashes.items():
            if sha(release.path(module, name)) != digest:
                raise ValueError(f"{module}/{name} differs from its manifest")
    model = json.loads((pbip_folder / "Bavaria.SemanticModel/model.bim").read_text(encoding="utf-8-sig"))
    model = model["model"]
    tables = {table["name"]: table for table in model["tables"]}
    for name, source in (
        ("Market hourly", r"\market_hourly.csv"), ("Market native 15m", r"\market_native_15m.csv"),
        ("Installed capacity", r"\installed_capacity.csv"),
        ("Battery economics", fr"\bankability\{release.version}\annual_comparison.csv"),
        ("Procurement", fr"\procurement\{release.version}\period_comparison.csv"),
    ):
        power_query = "\n".join(tables[name]["partitions"][0]["source"]["expression"])
        if source not in power_query:
            raise ValueError(f"Unexpected Power BI source for {name}")
    topo = pbip_folder / "Bavaria.Report/StaticResources/RegisteredResources/BavariaDistricts.topojson"
    if sha(topo) != bi["sha256"]["bavaria_kreise.topojson"]:
        raise ValueError("Power BI geometry differs from the shared export")
    features = release.read("bi", "bavaria_kreise.geojson")["features"]
    shapes = json.loads(topo.read_text(encoding="utf-8"))["objects"]["districts"]["geometries"]
    if {shape["id"] for shape in shapes} != {feature["properties"]["kreis_ags"] for feature in features}:
        raise ValueError("Geometry district keys differ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dax-json", type=Path, required=True, help="Single-object output from parity.dax")
    parser.add_argument("--powerbi", type=Path, required=True, help="Folder containing Bavaria.pbip")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    release = current_release()
    verify_shared_assets(release, args.powerbi)
    sql = sql_values(release)
    app = streamlit_values(release)
    dax = json.loads(args.dax_json.read_text(encoding="utf-8-sig"))
    if set(sql) != set(app) or set(sql) != set(dax):
        raise ValueError("Control keys differ across SQL, Streamlit and Power BI")
    checks = []
    for metric, reference in sql.items():
        values = [float(reference), float(app[metric]), float(dax[metric])]
        delta = max(values)-min(values)
        tolerance = 0 if metric.endswith("_hours") or metric == "district_count" else 0.01
        checks.append((metric, *values, delta, tolerance, "pass" if delta <= tolerance else "fail"))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["metric", "duckdb", "streamlit", "power_bi_dax", "max_difference", "tolerance", "status"])
        writer.writerows(checks)
    failed = [check[0] for check in checks if check[-1] != "pass"]
    if failed:
        raise SystemExit(f"Checks failed: {', '.join(failed)}")
    print(f"{len(checks)} checks passed; maximum numeric difference {max(check[-3] for check in checks):g}")


if __name__ == "__main__":
    main()
