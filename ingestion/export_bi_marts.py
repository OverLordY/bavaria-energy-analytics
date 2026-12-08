"""Materialize the verified market, geography, and Redispatch marts for BI clients."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import duckdb

MARKET = """
SELECT market_month, expected_hours, priced_hours, negative_hours,
       price_time_integral, pv_revenue_proxy_eur, priced_pv_mwh
FROM {table} WHERE resolution_minutes = {minutes} ORDER BY market_month
"""


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def export(conn, name, query, output):
    path = (output / name).as_posix().replace("'", "''")
    conn.execute(f"COPY ({query}) TO '{path}.csv' (FORMAT CSV, HEADER)")
    conn.execute(f"COPY ({query}) TO '{path}.parquet' (FORMAT PARQUET)")
    return conn.execute(f"SELECT count(*) FROM ({query})").fetchone()[0]


def check(value, message):
    if not value:
        raise ValueError(message)


def export_price_intervals(db, output):
    """Keep the original delivery grain and the hourly comparison series."""
    namespace = db.execute("SELECT current_database()").fetchone()[0].replace('"', '""')
    return export(db, "day_ahead_intervals", f"""
        SELECT start_utc, resolution_minutes, price_basis, price_eur_mwh
        FROM "{namespace}".market.fct_market_interval
        WHERE market_zone = 'DE-LU' AND market_date >= DATE '2025-01-01'
        ORDER BY resolution_minutes DESC, start_utc
    """, output)


def build(market, geo, redispatch, geometry, output, *, synthetic=False, release="2026-12-02"):
    output.mkdir(parents=True, exist_ok=True)
    counts, checks = {}, {}
    with duckdb.connect(str(market), read_only=True) as db:
        namespace = db.execute("SELECT current_database()").fetchone()[0].replace('"', '""')
        table = f'"{namespace}".market.mart_market_monthly'
        for name, minutes in (("market_hourly", 60), ("market_native_15m", 15)):
            counts[name] = export(db, name, MARKET.format(table=table, minutes=minutes), output)
        counts["day_ahead_intervals"] = export_price_intervals(db, output)
        checks["market_october_2025"] = db.execute(f"""SELECT resolution_minutes, sum(negative_hours),
                round(sum(pv_revenue_proxy_eur)/nullif(sum(priced_pv_mwh),0),2)
                FROM {table} WHERE market_month=DATE '2025-10-01' GROUP BY 1 ORDER BY 1 DESC""").fetchall()
        checks["market_all_hourly"] = db.execute(f"""SELECT sum(priced_hours), sum(negative_hours),
            round(sum(price_time_integral)/nullif(sum(priced_hours),0),2)
            FROM {table} WHERE resolution_minutes=60""").fetchone()
        if not synthetic:
            check([r[:2] for r in checks["market_october_2025"]] == [(60, 48.0), (15, 49.75)], "Market pilot regression")
        coverage = db.execute(f"""SELECT resolution_minutes, strftime(min(market_month), '%Y-%m'),
            strftime(max(market_month), '%Y-%m'), sum(priced_hours), sum(expected_hours)
            FROM {table} GROUP BY 1 ORDER BY 1 DESC""").fetchall()
        market_end = coverage[0][2]
        check(market_end in {"2025-12", "2026-12"}, "Expected a supported complete market year")
        through_year = int(market_end[:4])
        extended = through_year == 2026
        check(coverage == [(60, "2022-01", market_end, 43824, 43824),
                           (15, "2025-10", market_end, 10969, 10969)] if extended else
              coverage == [(60, "2022-01", market_end, 35064, 35064),
                           (15, "2025-10", market_end, 2209, 2209)], "Unexpected market interval coverage")
        check(counts["market_hourly"] == (60 if extended else 48)
              and counts["market_native_15m"] == (15 if extended else 3), "Unexpected market month coverage")
        counts["months"] = export(db, "months", """SELECT month_start::DATE AS month_start, year(month_start) AS year,
             strftime(month_start, '%Y-%m') AS year_month FROM range(TIMESTAMP '2022-01-01',
             TIMESTAMP '2027-01-01', INTERVAL 1 MONTH) AS t(month_start) ORDER BY month_start""", output)

    with duckdb.connect(str(geo), read_only=True) as db:
        mastr_snapshot = None if synthetic else db.execute("SELECT as_of FROM geo_parameters").fetchone()[0]
        queries = {
            "districts": """SELECT kreis_ags, kreis_name || ' (' || kreis_ags || ')' AS district_label,
                         kreis_type, regierungsbezirk_name FROM geo_kreis ORDER BY kreis_ags""",
            "installed_capacity": """SELECT kreis_ags, pv_gross_mwp, battery_net_mw, battery_usable_mwh,
                    pv_units, battery_units FROM mart_kreis_capacity ORDER BY kreis_ags""",
            "capacity_additions": """SELECT kreis_ags, data_year,
                    data_year::VARCHAR || CASE WHEN is_year_incomplete THEN ' YTD' ELSE '' END AS period,
                    pv_gross_mwp, battery_net_mw, battery_usable_mwh
                    FROM mart_kreis_additions ORDER BY data_year, kreis_ags""",
        }
        for name, query in queries.items():
            counts[name] = export(db, name, query, output)
        check([counts[k] for k in queries] == [96, 96, 480], "Unexpected district coverage")
        checks["bavaria_installed"] = db.execute("""SELECT sum(pv_gross_mwp),sum(battery_net_mw),
                      sum(battery_usable_mwh) FROM mart_kreis_capacity""").fetchone()
        checks["lichtenfels_installed"] = db.execute("""SELECT pv_gross_mwp,battery_net_mw,battery_usable_mwh
                      FROM mart_kreis_capacity WHERE kreis_ags='09478'""").fetchone()

    with duckdb.connect(str(redispatch), read_only=True) as db:
        counts["tso_coverage"] = export(db, "tso_coverage", """SELECT
               (publication_month || '-01')::DATE AS month_start, calendar_window, source_status,
               requested_days, days_with_starts, published_rows FROM monthly_coverage ORDER BY month_start""", output)
        counts["bavaria_pv_redispatch"] = export(db, "bavaria_pv_redispatch", """SELECT
               (publication_month || '-01')::DATE AS month_start, published_gwh AS pv_reduction_gwh
               FROM smard_official_monthly WHERE region='DE-BY' AND direction='decrease'
               AND category='solar_pv' ORDER BY month_start""", output)
        counts["germany_renewable_redispatch"] = export(db, "germany_renewable_redispatch", """SELECT
               (publication_month || '-01')::DATE AS month_start, breakdown, category, published_gwh
               FROM smard_official_monthly WHERE region='DE' ORDER BY month_start,breakdown,category""", output)
        checks["netztransparenz_rows"] = db.execute("SELECT sum(published_rows) FROM monthly_coverage").fetchone()[0]
        checks["smard_bavaria_2025_pv_gwh"] = db.execute("""SELECT sum(published_gwh) FROM smard_official_monthly
            WHERE region='DE-BY' AND direction='decrease' AND category='solar_pv'
            AND starts_with(publication_month,'2025')""").fetchone()[0]
        check(counts["tso_coverage"] == 36 and 24 <= counts["bavaria_pv_redispatch"] <= 36,
              "Unexpected Redispatch coverage")
        tso_through = db.execute("""SELECT max(CAST(publication_month || '-01' AS DATE) + requested_days::INT - 1)
            FROM monthly_coverage""").fetchone()[0]
        smard_through = db.execute("""SELECT max(publication_month) FROM smard_official_monthly
            WHERE region='DE-BY' AND direction='decrease' AND category='solar_pv'
            AND published_gwh IS NOT NULL""").fetchone()[0]

    raw = json.loads(geometry.read_text(encoding="utf-8"))
    features = raw["features"]
    with (output / "districts.csv").open(newline="", encoding="utf-8") as file:
        keys = {row["kreis_ags"] for row in csv.DictReader(file)}
    check(len(features) == 96 and {f["properties"]["kreis_ags"] for f in features} == keys, "Map keys differ")
    arcs, geometries = [], []
    for feature in features:
        key = feature["properties"]["kreis_ags"]
        geom = feature["geometry"]
        def add_rings(rings):
            indices = []
            for ring in rings:
                indices.append([len(arcs)])
                arcs.append(ring)
            return indices
        check(geom["type"] in ("MultiPolygon", "Polygon"), "Expected a polygon")
        indices = ([add_rings(polygon) for polygon in geom["coordinates"]]
                   if geom["type"] == "MultiPolygon" else add_rings(geom["coordinates"]))
        geometries.append({"id": key, "properties": {"name": key}, "type": geom["type"], "arcs": indices})
    topology = {"type": "Topology", "bbox": raw["bbox"], "objects": {
        "districts": {"type": "GeometryCollection", "geometries": geometries}}, "arcs": arcs}
    (output / "bavaria_kreise.topojson").write_text(json.dumps(topology, separators=(",", ":")) + "\n", encoding="utf-8")
    (output / "bavaria_kreise.geojson").write_bytes(geometry.read_bytes())
    write_json(output / "bi_manifest.json", {
        "release": release, "market_years": f"2022–{through_year}", "market_end_month": market_end,
        "data_status": "synthetic" if synthetic else "historical",
        "mastr_snapshot": mastr_snapshot,
        "bkg_boundary_version": raw["boundary_as_of"], "redispatch_tso_through": tso_through,
        "redispatch_smard_through_month": smard_through, "rows": counts, "controls": checks,
        "source_sha256": {name: sha(path) for name, path in (("market", market), ("geo", geo),
                                          ("redispatch", redispatch), ("geojson", geometry))},
        "sha256": {p.name: sha(p) for p in sorted(output.iterdir()) if p.is_file() and p.name != "bi_manifest.json"},
    })
    print(json.dumps(checks, indent=2, default=str))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("market", "geo", "redispatch", "geometry", "output"):
        p.add_argument(f"--{name}", type=Path, required=True)
    p.add_argument("--release", default="2026-12-02")
    build(**vars(p.parse_args()))
