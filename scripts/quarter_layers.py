"""Build aligned Forchheim and Price drivers layers for two matching quarters."""

import csv
from datetime import datetime, timedelta

import duckdb

from update_forchheim_weather import coverage, fetch_year, synthetic_year, write_hourly
from update_price_drivers import attach, export_comparison, extend_coverage, save_comparison
from export_bi_marts import export, sha as digest
from smard import midnight, write_json


def build_weather(output, prior_csv, prior_manifest, dates, *, synthetic):
    prior_start, prior_through, start, through = dates
    with prior_csv.open(encoding="utf-8", newline="") as file:
        rows = [(datetime.fromisoformat(row["start_utc"]), float(row["ghi_wm2"]))
                for row in csv.DictReader(file) if row["ghi_wm2"]]
    lower, upper = midnight(prior_start), midnight(prior_through + timedelta(days=1))
    earlier = [(stamp, value) for stamp, value in rows if lower <= stamp < upper]
    expected = [lower + timedelta(hours=index) for index in range((upper - lower) // timedelta(hours=1))]
    if [stamp for stamp, _ in earlier] != expected:
        raise ValueError("The annual Forchheim archive does not cover every hourly interval in the baseline quarter")

    output.mkdir()
    if synthetic:
        current, current_source = synthetic_year(start, through)
    else:
        raw = output / "raw"
        raw.mkdir()
        current, current_source = fetch_year(raw, start, through, require_complete=True)
        prior_source = next(row for row in prior_manifest["exports"] if row["from_delivery_date"] == "2026-01-01")
        for coordinate in ("grid_latitude", "grid_longitude"):
            if prior_source[coordinate] != current_source[coordinate]:
                raise ValueError("Forchheim grid cell changed since the annual baseline")

    earlier_source = {**coverage(prior_start, prior_through, earlier),
                      "source": "Verified 2026 annual weather export", "sha256": prior_manifest["csv_sha256"]}
    data = write_hourly(output, [*earlier, *current])
    meta = {key: value for key, value in prior_manifest.items()
            if key not in {"exports", "manifest_built_at_utc", "delivery_through", "csv_sha256"}}
    write_json(output / "forchheim_ghi_manifest.json", {
        **meta, "exports": [earlier_source, current_source],
        "delivery_through": through.isoformat(), "csv_sha256": digest(data),
    })
    return data


def build_drivers(output, baseline_db, current_db, weather_csv, dates, *, synthetic):
    output.mkdir()
    prior_start, prior_through, start, through = dates
    window = (prior_start, prior_through + timedelta(days=1), start, through + timedelta(days=1))
    with duckdb.connect() as db:
        attach(db, baseline_db, "baseline")
        attach(db, current_db, "current_market")
        db.execute("""
            CREATE TEMP TABLE quarter_hours AS
            SELECT * FROM baseline.market.mart_market_hour WHERE market_date >= ? AND market_date < ?
            UNION ALL
            SELECT * FROM current_market.market.mart_market_hour WHERE market_date >= ? AND market_date < ?
        """, window)
        db.execute("""
            CREATE TEMP VIEW prices AS
            SELECT start_utc, resolution_minutes, price_eur_mwh FROM quarter_hours WHERE market_zone = 'DE-LU'
        """)
        db.execute("""
            CREATE TEMP VIEW power AS
            SELECT start_utc, pv_mwh, wind_onshore_mwh, wind_offshore_mwh, net_load_mwh
            FROM quarter_hours WHERE power_region = 'DE'
        """)
        db.read_csv(str(weather_csv)).create_view("weather")
        result = export_comparison(db, output, dates)
        extend_coverage(db, result[0])
        calendar = """
            WITH cells AS (
                SELECT month(delivery_date) AS delivery_month, delivery_hour,
                       delivery_year, count(*) AS priced_hours, count_if(price_eur_mwh < 0) AS negative_hours,
                       100.0 * count_if(price_eur_mwh < 0) / count(*) AS negative_share_pct,
                       avg(demand_gw - pv_gw - wind_gw) AS mean_residual_gw
                FROM driver_hours GROUP BY ALL
            )
            SELECT a.delivery_month, a.delivery_hour,
                   a.priced_hours AS priced_hours_2026, b.priced_hours AS priced_hours_2027,
                   a.negative_hours AS negative_hours_2026, b.negative_hours AS negative_hours_2027,
                   b.negative_share_pct - a.negative_share_pct AS negative_share_change_pp,
                   a.mean_residual_gw AS mean_residual_gw_2026, b.mean_residual_gw AS mean_residual_gw_2027,
                   b.mean_residual_gw - a.mean_residual_gw AS mean_residual_change_gw
            FROM cells a JOIN cells b USING (delivery_month, delivery_hour)
            WHERE a.delivery_year = 2026 AND b.delivery_year = 2027
            ORDER BY a.delivery_month, a.delivery_hour
        """
        export(db, "price_driver_month_hour", calendar, output)
        largest = db.execute(f"""
            SELECT delivery_month, delivery_hour, negative_share_change_pp,
                   negative_hours_2026, priced_hours_2026, negative_hours_2027, priced_hours_2027
            FROM ({calendar})
            ORDER BY abs(negative_share_change_pp) DESC, delivery_month, delivery_hour LIMIT 1
        """).fetchone()
    hashes = {"baseline_market_duckdb": digest(baseline_db), "current_market_duckdb": digest(current_db),
              "forchheim_ghi_csv": digest(weather_csv)}
    checksummed = ("price_driver_month_hour.csv", "price_driver_month_hour.parquet")
    save_comparison(output, output, dates, result, hashes, synthetic=synthetic, additional_files=checksummed)
    return result[0], largest
