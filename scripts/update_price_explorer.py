"""Build a verified partial-year SMARD release for the local price explorer."""

import argparse
import csv
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlencode
from urllib.request import urlopen

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ingestion"))

from export_bi_marts import export, export_price_intervals, sha
from run_smard import build_models, check_and_summarize, fetch_records, seed_warehouse
from smard import BERLIN, FIELDS, download_windows, midnight, write_json

PRICE_EXPORT = "day_ahead_intervals"
ENERGY_CHARTS = "https://api.energy-charts.info/price"


def recover_prices(observations, staging, start, end):
    with observations.open(newline="", encoding="utf-8") as file:
        prices = {datetime.fromisoformat(row["start_utc"]): row
                  for row in csv.DictReader(file) if row["series"] == "day_ahead"}
    missing = [instant for instant, row in prices.items() if not row["value"]]
    if not missing:
        return observations, [], None
    if any(prices[instant]["resolution_minutes"] != "15" for instant in missing):
        raise ValueError("Price recovery requires missing native quarter-hour prices")

    first = max(start, min(missing).astimezone(BERLIN).date() - timedelta(days=1))
    last = min(end, max(missing).astimezone(BERLIN).date() + timedelta(days=2))
    window_start, window_end = midnight(first), midnight(last)
    url = f"{ENERGY_CHARTS}?{urlencode({'bzn': 'DE-LU', 'start': window_start.isoformat(), 'end': window_end.isoformat()})}"
    source_file = f"energy_charts_DE-LU_{first}_{last}.json"
    archive = observations.parent / "source_csv" / source_file
    cached = archive.is_file()
    if cached:
        payload = archive.read_bytes()
    else:
        with urlopen(url, timeout=30) as response:
            payload = response.read()
    data = json.loads(payload, parse_float=Decimal)
    if data["unit"] != "EUR / MWh" or "Bundesnetzagentur | SMARD.de" not in data["license_info"]:
        raise ValueError("Energy-Charts did not identify SMARD prices in EUR/MWh")
    backup = {}
    for unix_start, price in zip(data["unix_seconds"], data["price"], strict=True):
        instant = datetime.fromtimestamp(unix_start, UTC)
        if window_start <= instant < window_end:
            if instant in backup:
                raise ValueError(f"Duplicate Energy-Charts timestamp: {instant}")
            backup[instant] = Decimal(str(price)) if price is not None else None
    expected = {instant: row for instant, row in prices.items() if window_start <= instant < window_end}
    if set(backup) != set(expected) or any(value is None or not value.is_finite() for value in backup.values()):
        raise ValueError("Energy-Charts timestamps or coverage do not match the requested local dates")
    shared = {instant: Decimal(row["value"]) for instant, row in expected.items() if row["value"]}
    if len(shared) < 96 or any(backup[instant] != value for instant, value in shared.items()):
        raise ValueError("Energy-Charts prices could not be reconciled with the overlapping SMARD CSV")

    if not cached:
        temporary = archive.with_suffix(".json.tmp")
        temporary.write_bytes(payload)
        temporary.replace(archive)
    repairs = {prices[instant]["start_utc"]: str(backup[instant]) for instant in missing}
    repaired = staging / "observations_with_recovered_prices.csv"
    with observations.open(newline="", encoding="utf-8") as incoming, repaired.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        for row in csv.DictReader(incoming):
            if row["series"] == "day_ahead" and row["start_utc"] in repairs:
                row.update(value=repairs[row["start_utc"]], source_file=source_file)
            writer.writerow(row)
    record = {
        "source_file": source_file, "url": url, "sha256": sha(archive),
        "attribution": data["license_info"],
        "retrieved_at_utc": datetime.fromtimestamp(archive.stat().st_mtime, UTC).isoformat(),
        "recovered_native_intervals": len(missing), "matching_overlapping_intervals": len(shared),
        "recovered_delivery_dates": sorted({x.astimezone(BERLIN).date().isoformat() for x in missing}),
    }
    return repaired, missing, record


def comparison(db, through):
    return fetch_records(db, f"""
        WITH local_prices AS (
            SELECT timezone('Europe/Berlin', timezone('UTC', start_utc)) AS delivery,
                   resolution_minutes, price_eur_mwh
            FROM combined_prices
        ), available AS (
            SELECT resolution_minutes, year(delivery) AS year,
                   min(strftime(delivery, '%m-%d')) AS first_day,
                   max(strftime(delivery, '%m-%d')) AS last_day
            FROM local_prices WHERE year(delivery) IN ({through.year - 1}, {through.year})
            GROUP BY ALL
        ), matched AS (
            SELECT resolution_minutes, max(first_day) AS first_day, min(last_day) AS last_day
            FROM available GROUP BY 1 HAVING count(*) = 2 AND max(first_day) <= min(last_day)
        )
        SELECT resolution_minutes, year(delivery) AS year, min(delivery::date)::varchar AS from_local,
               max(delivery::date)::varchar AS through_local,
               count(price_eur_mwh) * resolution_minutes / 60.0 AS priced_hours,
               count_if(price_eur_mwh < 0) * resolution_minutes / 60.0 AS negative_hours,
               count(DISTINCT delivery::date) FILTER(WHERE price_eur_mwh < 0) AS negative_days,
               100.0 * count_if(price_eur_mwh < 0) / nullif(count(price_eur_mwh), 0) AS negative_pct,
               100.0 * count_if(price_eur_mwh < 0 AND hour(delivery) BETWEEN 12 AND 17)
                   / nullif(count(price_eur_mwh) FILTER(WHERE hour(delivery) BETWEEN 12 AND 17), 0) AS midday_pct
        FROM local_prices JOIN matched USING (resolution_minutes)
        WHERE year(delivery) IN ({through.year - 1}, {through.year})
            AND strftime(delivery, '%m-%d') BETWEEN first_day AND last_day
        GROUP BY 1, 2 ORDER BY 1 DESC, 2
    """)


def build(base_bi, output, through):
    start, end = date(through.year, 1, 1), through + timedelta(days=1)
    if start.year < 2026:
        raise ValueError("The price explorer extension starts with 2026")
    baseline = base_bi / f"{PRICE_EXPORT}.parquet"
    manifest = json.loads((base_bi / "bi_manifest.json").read_text(encoding="utf-8-sig"))
    if manifest.get("data_status", "historical") != "historical":
        raise ValueError("Use the historical BI release for local updates")
    if manifest["sha256"].get(baseline.name) != sha(baseline):
        raise ValueError("Baseline price interval checksum mismatch")
    history = output / "history"
    observations, source = download_windows(history, [(start, end)], False)

    with tempfile.TemporaryDirectory(prefix="price-build-", dir=output) as temp:
        staging = Path(temp)
        database = staging / "smard.duckdb"
        normalized, recovered, recovery = recover_prices(observations, staging, start, end)
        seed_warehouse(database, normalized, "history", start, end)
        build_models(database, staging)
        quality = check_and_summarize(database, "history", start, end)
        if any(row["expected_intervals"] != row["priced_intervals"] for row in quality["monthly"]):
            raise ValueError("At least one month has incomplete prices")

        with duckdb.connect(str(database), read_only=True) as db:
            exported = export_price_intervals(db, staging)
            if exported != sum(quality["modeled_intervals"].values()):
                raise ValueError("The price export did not include all validated intervals")

        bi = output / "bi" / manifest["release"]
        bi.mkdir(parents=True, exist_ok=True)
        boundary = midnight(start).replace(tzinfo=None).isoformat(sep=" ")
        with duckdb.connect() as db:
            db.read_parquet(str(baseline)).create_view("baseline_prices")
            db.read_parquet(str(staging / f"{PRICE_EXPORT}.parquet")).create_view("extension_prices")
            db.execute("CREATE TEMP TABLE recovered_prices(start_utc TIMESTAMP)")
            if recovered:
                db.executemany("INSERT INTO recovered_prices VALUES (?)", [(t.replace(tzinfo=None),) for t in recovered])
            db.execute(f"""CREATE TEMP VIEW combined_prices AS
                SELECT * FROM baseline_prices WHERE start_utc < TIMESTAMP '{boundary}'
                UNION ALL
                SELECT p.* REPLACE (p.price_basis ||
                    CASE WHEN EXISTS (
                        SELECT 1 FROM recovered_prices r
                        WHERE r.start_utc >= p.start_utc
                          AND r.start_utc < p.start_utc + p.resolution_minutes * INTERVAL 1 MINUTE
                    ) THEN '_energy_charts' ELSE '' END AS price_basis)
                FROM extension_prices p""")
            count = export(db, PRICE_EXPORT,
                           "SELECT * FROM combined_prices ORDER BY resolution_minutes DESC, start_utc", bi)
            quality["matched_price_windows"] = comparison(db, through)

        manifest["rows"][PRICE_EXPORT] = count
        files = [bi / f"{PRICE_EXPORT}.{ext}" for ext in ("csv", "parquet")]
        manifest["sha256"].update({file.name: sha(file) for file in files})
        manifest["price_explorer"] = {
            "data_status": "historical",
            "delivery_through": through.isoformat(),
            "retrieved_at_utc": next(item["retrieved_at_utc"] for item in source["exports"]
                                     if item["source_file"].startswith("price_")),
            "source": source["attribution"],
        }
        if recovery:
            manifest["price_explorer"]["recovery"] = recovery
        quality["price_explorer"] = manifest["price_explorer"]
        write_json(output / "quality_summary.json", quality)
        write_json(bi / "bi_manifest.json", manifest)
    print(f"Verified price explorer delivery dates through {through:%Y-%m-%d} in {bi}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-bi", type=Path, default=ROOT / "data/local/bi/2026-12-02")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True, help="Last Berlin delivery date, inclusive")
    args = parser.parse_args()
    build(args.base_bi.resolve(), args.output.resolve(), args.through)
