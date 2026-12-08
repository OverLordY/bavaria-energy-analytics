"""Build the portfolio demo with deterministic synthetic data and the production models."""

import argparse
import csv
from datetime import date, datetime, timedelta, UTC
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ingestion"))

from export_bi_marts import build as export_bi
from run_smard import build_models, check_and_summarize, seed_warehouse
from smard import BERLIN, NATIVE_FROM, FIELDS, midnight, observation, write_json

RELEASE = "2026-12-02"
START = date(2022, 1, 1)
QUARTER = timedelta(minutes=15)
HOUR = timedelta(hours=1)


def fixture_power(hour):
    local = hour.astimezone(BERLIN)
    seasonal = 0.8 + 0.17 * math.sin((local.month - 3) * math.tau / 12)
    return 4.65 * seasonal * max(0.0, math.sin((local.hour - 6) * math.pi / 12)) if 7 <= local.hour <= 17 else 0.0


def fixture_market(root, through_year=2025, *, start=START, close=None):
    close = close or date(through_year + 1, 1, 1)
    folder = root / "history"
    folder.mkdir()
    observations = folder / "observations.csv"
    first, end, switch = (midnight(d) for d in (start, close, NATIVE_FROM))
    with observations.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(FIELDS)
        for i in range((end - first) // HOUR):
            hour = first + i * HOUR
            local = hour.astimezone(BERLIN)
            seasonal = 7 * math.cos(local.month * math.tau / 12) + (local.year - 2022) * 2
            daytime = 10 if local.weekday() >= 5 else 20
            price = round(seasonal + (daytime if 10 <= local.hour < 15 else 133 if 17 <= local.hour < 21 else 77), 2)
            price += 4 * (local.day % 5)
            if 11 <= local.hour < 14 and local.day % 9 == 0:
                price -= 35
            if hour < switch:
                writer.writerow(observation("day_ahead", 60, hour, price, "synthetic"))
            for j, offset in enumerate((-18, -6, 6, 18)):
                instant = hour + j * QUARTER
                if hour >= switch:
                    writer.writerow(observation("day_ahead", 15, instant, price + offset, "synthetic"))
                inputs = (fixture_power(hour) * 950, 2100 + 50 * (i % 7), 775 + 17 * (i % 11),
                          10000 + 125 * ((local.hour + 1) % 8))
                for name, value in zip(("pv_actual", "wind_onshore_actual", "wind_offshore_actual",
                                        "net_load_actual"), inputs, strict=True):
                    writer.writerow(observation(name, 15, instant, round(value, 6), "synthetic"))
    database = folder / "smard.duckdb"
    seed_warehouse(database, observations, "synthetic", start, close)
    build_models(database, folder)
    quality = check_and_summarize(database, "synthetic", start, close)
    if start <= date(2025, 10, 26) < close:
        with duckdb.connect(str(database), read_only=True) as db:
            coverage = db.execute("""
                SELECT (SELECT count(*) FROM market.mart_market_hour WHERE market_date=DATE '2025-10-26'),
                       (SELECT count(*) FROM market.mart_market_quarter WHERE market_date=DATE '2025-10-26')
            """).fetchone()
            if coverage != (25, 100):
                raise ValueError(f"Synthetic DST regression failed: {coverage}")
    write_json(folder / "quality_summary.json", quality)
    return database


def fixture_pv(root, through_year=2025):
    source = root / "inputs" / "synthetic_pv"
    source.mkdir(parents=True)
    for year in range(2022, through_year + 1):
        first, end = [midnight(date(value, 1, 1)) for value in (year, year + 1)]
        rows = (end - first) // HOUR
        for name, seconds in ((f"pvgis6_{year}", 649.008), (f"pvgis6_era5_{year}", 1800)):
            file = source / f"{name}.csv"
            with file.open("w", newline="", encoding="utf-8") as out:
                writer = csv.writer(out)
                writer.writerow(("Time", "Peak Power Unit", "Peak Power", "Power"))
                for i in range(rows):
                    stamp = first + i * HOUR
                    point = (stamp + timedelta(seconds=seconds)).astimezone(UTC).replace(tzinfo=None)
                    value = "NaN" if i == 800 and seconds < 1000 else round(fixture_power(stamp) * 1e6)
                    writer.writerow((point.isoformat(), "kWp", 5000, value))
            write_json(file.with_suffix(".source.json"), {
                "data_status": "synthetic", "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
                "rows": rows, "utc_first": first.isoformat(), "utc_end_exclusive": end.isoformat(), "year": year,
            })
    return source


def district_fixture():
    for index in range(96):
        ags = f"09{index+1:03}"
        west, south = 9.2 + (index % 12) * 0.36, 47.15 + (index // 12) * 0.42
        east, north = west + 0.35, south + 0.41
        ring = [[round(x, 4), round(y, 4)] for x, y in (
            (west, south), (west, north), (east, north), (east, south), (west, south)
        )]
        yield {
            "type": "Feature", "properties": {"kreis_ags": ags, "kreis_name": f"Sample district {index+1:02}",
            "kreis_type": "Synthetic district" if index < 71 else "Synthetic city",
            "regierungsbezirk_name": f"Sample region {1 + index % 7}"},
            "geometry": {"type": "Polygon", "coordinates": [ring]},
        }


def fixture_geo(root, release=RELEASE):
    directory = root / "geo" / release
    directory.mkdir(parents=True)
    geometry, database = directory / "bavaria_kreise.geojson", directory / "bavaria_geo.duckdb"
    features = list(district_fixture())
    write_json(geometry, {"type": "FeatureCollection", "bbox": [9.2, 47.15, 13.51, 50.5],
                          "boundary_as_of": "synthetic", "features": features})
    with duckdb.connect(str(database)) as db:
        db.execute("""CREATE TABLE geo_kreis(kreis_ags VARCHAR, kreis_name VARCHAR, kreis_type VARCHAR,
                      regierungsbezirk_name VARCHAR)""")
        db.executemany("INSERT INTO geo_kreis VALUES (?,?,?,?)", [tuple(f["properties"].values()) for f in features])
        db.execute("""
            CREATE TABLE mart_kreis_capacity AS
            WITH seeds AS (SELECT kreis_ags, row_number() OVER (ORDER BY kreis_ags) AS id FROM geo_kreis)
            SELECT kreis_ags, (id*7%83+5)*3.2 AS pv_gross_mwp, (id*3%51+2)*0.7 AS battery_net_mw,
                (id*3%51+2)*1.3 AS battery_usable_mwh, id*12 AS pv_units, id*4 AS battery_units FROM seeds
        """)
        db.execute("""
            CREATE TABLE mart_kreis_additions AS
            SELECT kreis_ags, y AS data_year, y=2026 AS is_year_incomplete,
                pv_gross_mwp * pv_share AS pv_gross_mwp,
                battery_net_mw * battery_share AS battery_net_mw,
                battery_usable_mwh * battery_share AS battery_usable_mwh
            FROM mart_kreis_capacity CROSS JOIN (
                VALUES (2022, .14, .09), (2023, .19, .13), (2024, .24, .20),
                       (2025, .26, .33), (2026, .17, .25)
            ) AS years(y, pv_share, battery_share)
        """)
    return database, geometry


def fixture_redispatch(root, release=RELEASE):
    path = root / "redispatch" / release / "redispatch.duckdb"
    path.parent.mkdir(parents=True)
    with duckdb.connect(str(path)) as db:
        db.execute("""
            CREATE TABLE monthly_coverage AS
            SELECT strftime(month, '%Y-%m') AS publication_month, 'synthetic' AS source_status,
                   CASE WHEN i=35 THEN 'partial' ELSE 'whole_month' END AS calendar_window,
                   CASE WHEN i=35 THEN 2 ELSE day(last_day(month)) END AS requested_days,
                   CASE WHEN i=35 THEN 1 ELSE day(last_day(month))-2 END AS days_with_starts,
                   CASE WHEN i=35 THEN 9 ELSE 135+27*(i%9) END AS published_rows
            FROM range(DATE '2024-01-01', DATE '2027-01-01', INTERVAL 1 MONTH)
                WITH ORDINALITY AS months(month,i0), LATERAL (SELECT i0-1 AS i)
        """)
        db.execute("""
            CREATE TABLE smard_official_monthly AS
            SELECT publication_month, 'DE-BY' AS region, 'decrease' AS direction,
                   'solar_pv' AS category, 'technology' AS breakdown,
                   (64+12*(row_number() OVER (ORDER BY publication_month)%13))/10.0 AS published_gwh
            FROM monthly_coverage WHERE publication_month <= '2026-07'
            UNION ALL
            SELECT publication_month, 'DE', 'decrease', category, 'causing_network_level', factor*11.0
            FROM monthly_coverage CROSS JOIN (VALUES ('transmission',7),('distribution',3)) AS n(category,factor)
            WHERE publication_month <= '2026-07'
        """)
    return path


def scenarios(root, market, pv, through_year=2025, release=RELEASE):
    outputs = {}
    for kind, args in (
        ("bankability", ["--pvgis", str(pv)]),
        ("procurement", ["--bankability-db", str(root / "bankability" / release / "bankability.duckdb")]),
    ):
        output = root / kind / release
        subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "scenarios" / f"run_{kind}.py"),
             "--market-db", str(market), "--assumptions", str(ROOT / "scenarios" / f"{kind}_assumptions.json"),
             "--output", str(output), "--through-year", str(through_year), *args], check=True,
        )
        manifest_file = output / "source_manifest.json"
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        manifest["data_status"] = "synthetic"
        manifest["market_source"] = "Deterministic portfolio fixture"
        write_json(manifest_file, manifest)
        outputs[kind] = output
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "local" / "fixture")
    parser.add_argument("--through-year", type=int, choices=(2025, 2026), default=2025)
    parser.add_argument("--release", default=RELEASE)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if list(out.iterdir()):
        parser.error("Choose an empty output directory for the fixture build")
    market = fixture_market(out, args.through_year)
    pv = fixture_pv(out, args.through_year)
    geo, geometry = fixture_geo(out, args.release)
    redispatch = fixture_redispatch(out, args.release)
    scenarios(out, market, pv, args.through_year, args.release)
    export_bi(market, geo, redispatch, geometry, out / "bi" / args.release, synthetic=True, release=args.release)
    print(f"Synthetic portfolio marts are ready in {out}")


if __name__ == "__main__":
    main()
