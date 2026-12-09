"""Export comparable SMARD price-driver hours and grouped results for local Streamlit."""

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import tempfile

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ingestion"))

from export_bi_marts import sha
from price_driver_mart import export_driver_marts
from run_smard import build_models, fetch_records, seed_warehouse
from smard import midnight, write_json

RELEASE = "2026-12-02"
LOCAL = ROOT / "data/local"

def inputs(bi, weather, *, synthetic):
    data_path = bi / "day_ahead_intervals.parquet"
    price_manifest = json.loads((bi / "bi_manifest.json").read_text(encoding="utf-8-sig"))
    prices_hash = sha(data_path)
    market_status = "synthetic" if synthetic else "historical"
    if price_manifest.get("data_status", "historical") != market_status or (
        price_manifest["sha256"].get(data_path.name) != prices_hash
    ):
        raise ValueError(f"Use a verified {market_status} price export")
    ghi_path = weather / "forchheim_ghi_hourly.csv"
    ghi_manifest = json.loads((weather / "forchheim_ghi_manifest.json").read_text(encoding="utf-8-sig"))
    ghi_hash = sha(ghi_path)
    weather_status = "synthetic" if synthetic else "historical_satellite_estimate"
    if ghi_manifest["data_status"] != weather_status or ghi_manifest["csv_sha256"] != ghi_hash:
        raise ValueError(f"Use a verified {market_status} weather export")
    return data_path, ghi_path, {"price_parquet": prices_hash, "forchheim_ghi_csv": ghi_hash}


def export_comparison(db, staging, dates):
    """Export matched hourly rows using the prices, power and weather views."""
    prior_start, prior_through, start, through = dates
    db.execute("""
        CREATE TEMP TABLE hours AS
        SELECT unnest(generate_series(timezone('UTC', ?::TIMESTAMPTZ),
                      timezone('UTC', ?::TIMESTAMPTZ) - INTERVAL 1 HOUR, INTERVAL 1 HOUR)) AS start_utc
        UNION ALL
        SELECT unnest(generate_series(timezone('UTC', ?::TIMESTAMPTZ),
                      timezone('UTC', ?::TIMESTAMPTZ) - INTERVAL 1 HOUR, INTERVAL 1 HOUR))
    """, [midnight(prior_start), midnight(prior_through + timedelta(days=1)),
          midnight(start), midnight(through + timedelta(days=1))])
    db.execute("""
        CREATE TEMP TABLE driver_hours AS
        SELECT h.start_utc, berlin::DATE AS delivery_date, year(berlin) AS delivery_year,
               hour(berlin) AS delivery_hour, p.price_eur_mwh::DOUBLE AS price_eur_mwh,
               pv_mwh / 1000.0 AS pv_gw, wind_onshore_mwh / 1000.0 AS wind_onshore_gw,
               wind_offshore_mwh / 1000.0 AS wind_offshore_gw,
               (wind_onshore_mwh + wind_offshore_mwh) / 1000.0 AS wind_gw,
               net_load_mwh / 1000.0 AS demand_gw, w.ghi_wm2
        FROM hours h
        LEFT JOIN prices p ON h.start_utc = p.start_utc AND p.resolution_minutes = 60
        LEFT JOIN power a ON h.start_utc = a.start_utc
        LEFT JOIN weather w ON (h.start_utc AT TIME ZONE 'UTC') = w.start_utc::TIMESTAMPTZ
        CROSS JOIN LATERAL (SELECT timezone('Europe/Berlin', h.start_utc AT TIME ZONE 'UTC') AS berlin)
    """)
    return export_driver_marts(db, staging)


def extend_coverage(db, summary):
    """Add the irradiance overlap and residual-load metrics used in release findings."""
    metrics = {row["delivery_year"]: row for row in fetch_records(db, """
        SELECT delivery_year, avg(demand_gw - pv_gw - wind_gw) AS mean_residual_gw,
               count_if(ghi_wm2 >= 300) AS ghi_ge_300_hours,
               count_if(price_eur_mwh < 0 AND ghi_wm2 >= 300) AS negative_and_ghi_ge_300_hours
        FROM driver_hours GROUP BY delivery_year
    """)}
    for row in summary:
        row.update(metrics[row["delivery_year"]])


def save_comparison(staging, output, dates, result, input_hashes, *, synthetic, additional_files=()):
    prior_start, prior_through, start, through = (day.isoformat() for day in dates)
    summary, cutoffs = result
    files = ("price_driver_hours.csv", "price_driver_hours.parquet",
             "price_driver_groups.csv", "price_driver_groups.parquet", *additional_files)
    manifest = "price_driver_manifest.json"
    write_json(staging / manifest, {
        "data_status": "synthetic" if synthetic else "historical",
        "delivery_through": through, "prior_from": prior_start, "prior_through": prior_through,
        "current_from": start, "time_zone": "Europe/Berlin", "power_region": "DE", "price_zone": "DE-LU",
        "threshold_reference": "Pooled matched hours across both years",
        "thresholds": cutoffs, "coverage": summary, "input_sha256": input_hashes,
        "sha256": {name: sha(staging / name) for name in files},
    })
    if staging != output:
        for name in (*files, manifest):
            (staging / name).replace(output / name)
    print(f"Verified price-driver hours through {through}: {sum(r['expected_hours'] for r in summary)}")


def compare_dates(through):
    return date(through.year - 1, 1, 1), through.replace(year=through.year - 1), date(through.year, 1, 1), through


def attach(db, path, alias):
    filename = path.resolve().as_posix().replace("'", "''")
    db.execute(f"ATTACH '{filename}' AS {alias} (READ_ONLY)")


def build_from_market(market, bi, weather, output, through, *, synthetic=False):
    """Reuse the already verified market fact table for both comparison years."""
    prices, ghi, hashes = inputs(bi, weather, synthetic=synthetic)
    dates = compare_dates(through)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="price-drivers-", dir=output) as temp:
        staging = Path(temp)
        with duckdb.connect() as db:
            attach(db, market, "annual")
            mode = "synthetic" if synthetic else "history"
            if db.execute("SELECT mode FROM annual.raw.smard_window").fetchall() != [(mode,)]:
                raise ValueError(f"Expected a {mode} market database for Price drivers")
            db.execute("""
                CREATE TEMP VIEW power AS
                SELECT start_utc, pv_mwh, wind_onshore_mwh, wind_offshore_mwh, net_load_mwh
                FROM annual.market.mart_market_hour WHERE power_region = 'DE'
            """)
            db.read_parquet(str(prices)).create_view("prices")
            db.read_csv(str(ghi)).create_view("weather")
            summary, cutoffs = export_comparison(db, staging, dates)
            extend_coverage(db, summary)
        hashes["market_duckdb"] = sha(market)
        save_comparison(staging, output, dates, (summary, cutoffs), hashes, synthetic=synthetic)


def build(prior_db, current_history, bi, weather, output, through):
    """Combine the historical warehouse with a separate partial-year export."""
    prices, ghi, hashes = inputs(bi, weather, synthetic=False)
    dates = compare_dates(through)
    observations = current_history / "observations.csv"
    smard_manifest = json.loads((current_history / "source_manifest.json").read_text(encoding="utf-8-sig"))
    source_hash = sha(observations)
    if source_hash != smard_manifest["normalized_sha256"]:
        raise ValueError("SMARD current-year observations checksum mismatch")

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="smard-power-", dir=output) as temp:
        staging = Path(temp)
        power_db = staging / "power.duckdb"
        seed_warehouse(power_db, observations, "history", dates[2], through + timedelta(days=1))
        build_models(power_db, staging, select=("+int_smard_power", "raw_contract"))
        with duckdb.connect() as db:
            attach(db, prior_db, "prior")
            attach(db, power_db, "current_power")
            db.execute(f"""
                CREATE TEMP VIEW power AS
                SELECT start_utc, pv_mwh, wind_onshore_mwh, wind_offshore_mwh, net_load_mwh
                FROM prior.market.mart_market_hour WHERE market_year = {dates[0].year}
                UNION ALL
                SELECT start_utc, pv_mwh, wind_onshore_mwh, wind_offshore_mwh, net_load_mwh
                FROM current_power.market.int_smard_power
                WHERE resolution_minutes = 60 AND power_region = 'DE'
            """)
            db.read_parquet(str(prices)).create_view("prices")
            db.read_csv(str(ghi)).create_view("weather")
            result = export_comparison(db, staging, dates)
        hashes.update(prior_duckdb=sha(prior_db), normalized_current_smard=source_hash)
        save_comparison(staging, output, dates, result, hashes, synthetic=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, required=True, help="Last Berlin delivery date, inclusive")
    parser.add_argument("--prior-db", type=Path, default=LOCAL / "history/smard.duckdb")
    parser.add_argument("--current-history", type=Path, help="Normalized SMARD export ending on the date in --through")
    parser.add_argument("--bi", type=Path, default=LOCAL / "bi" / RELEASE)
    parser.add_argument("--weather", type=Path, default=LOCAL / "weather" / RELEASE)
    parser.add_argument("--output", type=Path, default=LOCAL / "price-drivers" / RELEASE)
    args = parser.parse_args()
    current_history = args.current_history or LOCAL / "price-explorer" / args.through.isoformat() / "history"
    build(args.prior_db.resolve(), current_history.resolve(), args.bi.resolve(), args.weather.resolve(),
          args.output.resolve(), args.through)
