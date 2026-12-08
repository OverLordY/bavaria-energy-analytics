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
from run_smard import build_models, seed_warehouse
from smard import midnight, write_json

RELEASE = "2026-12-02"
LOCAL = ROOT / "data/local"

def build(prior_db, current_history, bi, weather, output, through):
    start = date(through.year, 1, 1)
    prior_start = date(through.year - 1, 1, 1)
    prior_through = through.replace(year=through.year - 1)
    end, prior_end = through + timedelta(days=1), prior_through + timedelta(days=1)

    data_path = bi / "day_ahead_intervals.parquet"
    price_manifest = json.loads((bi / "bi_manifest.json").read_text(encoding="utf-8-sig"))
    prices_hash = sha(data_path)
    if price_manifest.get("data_status", "historical") != "historical" or (
        price_manifest["sha256"].get(data_path.name) != prices_hash
    ):
        raise ValueError("Use the verified historical price export")
    observations = current_history / "observations.csv"
    smard_manifest = json.loads((current_history / "source_manifest.json").read_text(encoding="utf-8-sig"))
    source_hash = sha(observations)
    if source_hash != smard_manifest["normalized_sha256"]:
        raise ValueError("SMARD current-year observations checksum mismatch")
    ghi_path = weather / "forchheim_ghi_hourly.csv"
    ghi_manifest = json.loads((weather / "forchheim_ghi_manifest.json").read_text(encoding="utf-8-sig"))
    ghi_hash = sha(ghi_path)
    if ghi_manifest["data_status"] != "historical_satellite_estimate" or ghi_manifest["csv_sha256"] != ghi_hash:
        raise ValueError("Use the verified historical weather export")

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="smard-power-", dir=output) as temp:
        staging = Path(temp)
        power_db = staging / "power.duckdb"
        seed_warehouse(power_db, observations, "history", start, end)
        build_models(power_db, staging, select=("+int_smard_power", "raw_contract"))
        with duckdb.connect() as db:
            prior = prior_db.as_posix().replace("'", "''")
            current = power_db.as_posix().replace("'", "''")
            db.execute(f"ATTACH '{prior}' AS prior (READ_ONLY)")
            db.execute(f"ATTACH '{current}' AS current_power (READ_ONLY)")
            db.read_parquet(str(data_path)).create_view("prices")
            db.read_csv(str(ghi_path)).create_view("weather")
            db.execute("""
                CREATE TEMP TABLE hours AS
                SELECT unnest(generate_series(timezone('UTC', ?::TIMESTAMPTZ),
                              timezone('UTC', ?::TIMESTAMPTZ) - INTERVAL 1 HOUR, INTERVAL 1 HOUR)) AS start_utc
                UNION ALL
                SELECT unnest(generate_series(timezone('UTC', ?::TIMESTAMPTZ),
                              timezone('UTC', ?::TIMESTAMPTZ) - INTERVAL 1 HOUR, INTERVAL 1 HOUR))
            """, [midnight(prior_start), midnight(prior_end), midnight(start), midnight(end)])
            db.execute("""
                CREATE TEMP TABLE driver_hours AS
                WITH power AS (
                    SELECT start_utc, pv_mwh, wind_onshore_mwh, wind_offshore_mwh, net_load_mwh
                    FROM prior.market.mart_market_hour WHERE market_year = ?
                    UNION ALL
                    SELECT start_utc, pv_mwh, wind_onshore_mwh, wind_offshore_mwh, net_load_mwh
                    FROM current_power.market.int_smard_power
                    WHERE resolution_minutes = 60 AND power_region = 'DE'
                )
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
            """, [prior_start.year])
            summary, cutoffs = export_driver_marts(db, staging)

        files = ("price_driver_hours.csv", "price_driver_hours.parquet",
                 "price_driver_groups.csv", "price_driver_groups.parquet")
        manifest = "price_driver_manifest.json"
        write_json(staging / manifest, {
            "data_status": "historical", "delivery_through": through.isoformat(), "prior_from": prior_start.isoformat(),
            "prior_through": prior_through.isoformat(), "current_from": start.isoformat(), "time_zone": "Europe/Berlin",
            "power_region": "DE", "price_zone": "DE-LU", "threshold_reference": "Pooled matched hours across both years",
            "thresholds": cutoffs, "coverage": summary,
            "input_sha256": {"prior_duckdb": sha(prior_db), "normalized_current_smard": source_hash,
                             "price_parquet": prices_hash, "forchheim_ghi_csv": ghi_hash},
            "sha256": {name: sha(staging / name) for name in files},
        })
        for name in (*files, manifest):
            (staging / name).replace(output / name)
    print(f"Verified price-driver hours through {through}: {sum(r['expected_hours'] for r in summary)}")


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
