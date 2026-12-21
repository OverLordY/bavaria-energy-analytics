"""Build the verified Bavarian PV/battery map release in DuckDB, CSV and GeoJSON."""

import argparse
from collections import Counter
import csv
from datetime import date
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import duckdb

from mastr_archive import sha256

REGIONS = {
    "091": "Oberbayern", "092": "Niederbayern", "093": "Oberpfalz",
    "094": "Oberfranken", "095": "Mittelfranken", "096": "Unterfranken", "097": "Schwaben",
}
BKG_PRODUCT = "https://gdz.bkg.bund.de/index.php/default/wfs-verwaltungsgebiete-1-250-000-stand-01-01-wfs-vg250.html"
MASTR_PRODUCT = "https://www.marktstammdatenregister.de/MaStR/Datendownload"
LICENCE = "https://www.govdata.de/dl-de/by-2-0"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def open_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value, compact=False):
    style = {"separators": (",", ":")} if compact else {"indent": 2}
    path.write_text(json.dumps(value, ensure_ascii=False, default=str, **style) + "\n", encoding="utf-8")


def file_sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def load_bkg(path, expected_count=None):
    raw = open_json(path)
    count = len(raw["features"])
    require(count > 0 and count == raw["numberMatched"] == raw["numberReturned"],
            f"Missing or incomplete features in {path.name}")
    require(expected_count is None or count == expected_count, f"Unexpected count in {path.name}")
    require(raw["crs"]["properties"]["name"].endswith("::4326"), f"Unexpected CRS in {path.name}")
    features = {f["properties"]["ags"]: f for f in raw["features"]}
    require(len(features) == count, f"Duplicate AGS in {path.name}")
    require(all(f["properties"]["lkz"] == "BY" for f in features.values()), "Non-Bavarian BKG feature")
    return raw, features


def verify_geometry(geometry):
    require(geometry["type"] in ("MultiPolygon", "Polygon"), "Unexpected BKG geometry type")
    polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    require(bool(polygons), "Empty BKG geometry")
    for polygon in polygons:
        require(bool(polygon), "Empty BKG polygon")
        for ring in polygon:
            require(len(ring) >= 4 and ring[0] == ring[-1], "Unclosed or short BKG ring")
            require(all(len(p) == 2 and 8.8 < p[0] < 14.1 and 47.15 < p[1] < 50.7 for p in ring),
                    "BKG coordinate outside the expected Bavaria bounds")


def geography(source, output, boundary_as_of):
    raw_k, districts = load_bkg(source / "vg250_krs_BY.json", 96)
    raw_g, municipal = load_bkg(source / "vg250_gem_BY.json")
    raw_r, rural = load_bkg(source / "vg250_krs_09478.json", 1)
    require(rural.keys() == {"09478"} and rural["09478"]["geometry"] == districts["09478"]["geometry"],
            "Rural BKG polygon differs between the pilot and Bavaria queries")
    rows, features = [], []
    for key, feature in sorted(districts.items()):
        props = feature["properties"]
        require(re.fullmatch(r"09[1-7][0-9]{2}", key) and props["ars"].startswith(key),
                f"Inconsistent BKG Kreis AGS/ARS: {key}")
        verify_geometry(feature["geometry"])
        row = dict(kreis_ags=key, kreis_name=props["gen"], kreis_type=props["bez"],
                   regierungsbezirk_ags=key[:3], regierungsbezirk_name=REGIONS[key[:3]])
        rows.append(row)
        features.append({"type": "Feature", "id": key, "properties": row, "geometry": feature["geometry"]})
    require(Counter(row["kreis_type"] for row in rows) == {"Landkreis": 71, "Kreisfreie Stadt": 25},
            "Unexpected Kreis types")
    require({row["regierungsbezirk_ags"] for row in rows} == REGIONS.keys(), "Missing Regierungsbezirk")

    municipalities = []
    for key, feature in sorted(municipal.items()):
        props = feature["properties"]
        require(re.fullmatch(r"09[1-7][0-9]{5}", key) and key[:5] in districts and props["ars"].startswith(key[:5]),
                f"Invalid or orphaned BKG municipality: {key}")
        municipalities.append(dict(gemeinde_ags=key, kreis_ags=key[:5],
                                   gemeinde_name=props["gen"], gemeinde_type=props["bez"]))
    require({row["kreis_ags"] for row in municipalities} == districts.keys(), "Kreis without municipality keys")
    write_csv(output / "dim_kreis.csv", rows)
    write_csv(output / "bkg_gemeinde_kreis.csv", municipalities)
    write_json(output / "bavaria_kreise.geojson", {
        "type": "FeatureCollection", "bbox": raw_k["bbox"],
        "attribution": (f"© BKG ({raw_k['timeStamp'][:4]}) dl-de/by-2-0; Datenquellen: "
                        "https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf"),
        "changes": "Auszug Bayern und Auswahl der Attribute; Geometrien unverändert.",
        "boundary_as_of": boundary_as_of.isoformat(), "features": features,
    }, compact=True)
    metadata = {}
    for stem, obj in (("vg250_krs_BY", raw_k), ("vg250_gem_BY", raw_g), ("vg250_krs_09478", raw_r)):
        metadata[stem] = {
            "url": (source / f"{stem}_url.txt").read_text(encoding="utf-8-sig").strip(),
            "retrieved_at_utc": obj["timeStamp"], "feature_count": obj["numberReturned"],
            "sha256": sha256((source / f"{stem}.json").read_bytes()),
        }
    return metadata


def catalog_check(units):
    catalog = {row.findtext("Id"): row.findtext("Wert")
               for row in ET.parse(units / "Katalogwerte.xml").getroot()}
    selected = {"35": "In Betrieb", "37": "Vorübergehend stillgelegt", "38": "Endgültig stillgelegt",
                "84": "Deutschland", "524": "Batterie", "1403": "Bayern"}
    require(all(catalog.get(code) == label for code, label in selected.items()),
            "MaStR catalogue codes changed. Review filters before building.")
    return selected


def export(con, query, path, format_name):
    quoted = path.as_posix().replace("'", "''")
    con.execute(f"COPY ({query}) TO '{quoted}' (FORMAT {format_name})")


def select_rows(con, sql):
    cur = con.execute(sql)
    columns = [column[0] for column in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def read_table(con, name, files, header):
    con.execute(f"CREATE TABLE {name} AS SELECT * FROM read_csv(?, header=true, all_varchar=true, auto_detect=true)", [files])
    cols = [row[1] for row in con.execute(f"PRAGMA table_info('{name}')").fetchall()]
    require(cols == header, f"Unexpected input schema in {name}: {cols}")


def verify_marts(con, output, rural, rural_records, reference_date=None):
    checks = [
        ("Stock: 96 districts with unique AGS", "SELECT count(*) = 96 AND count(DISTINCT kreis_ags) = 96 FROM mart_kreis_capacity"),
        ("Flows: 480 distinct Kreis-years", "SELECT count(*) = 480 AND count(DISTINCT (kreis_ags, data_year)) = 480 FROM mart_kreis_additions"),
        ("All districts and years have PV/BESS observations", "SELECT min(pv_units) > 0 AND min(battery_units) > 0 FROM geo_kreis_period"),
        ("All mapped/unmapped operating units reconcile to raw counts", """
           SELECT count(*) = coalesce(sum_q, 0) FROM geo_units
           CROSS JOIN (SELECT sum(units) AS sum_q FROM qa_mastr_mapping WHERE in_operation)
           WHERE in_operation GROUP BY sum_q"""),
        ("All district stock and additions counts and known net MW reconcile to eligible facts", """
           WITH m AS (
               SELECT period, data_year, sum(pv_units) AS pv, sum(battery_units) AS battery,
                   sum(pv_net_mw) + sum(battery_net_mw) AS net_mw
               FROM geo_kreis_period GROUP BY ALL
           ), f AS (
               SELECT period, unit_year, count(*) FILTER (WHERE technology='pv') AS pv,
                   count(*) FILTER (WHERE technology='battery') AS battery,
                   cast(sum(net_kw)/1000 AS DECIMAL(24,9)) AS net_mw
               FROM geo_eligible_unit_periods WHERE kreis_ags IS NOT NULL GROUP BY ALL
           )
           SELECT count(*) = 6 AND bool_and(m.pv=f.pv AND m.battery=f.battery AND m.net_mw=f.net_mw)
           FROM m JOIN f ON (m.period, m.data_year) = (f.period, f.unit_year)"""),
        ("Energy totals reconcile and no usable battery MWh is counted twice per period", """
           WITH m AS (
               SELECT period, data_year, sum(battery_assets_with_usable_energy) AS n,
                   sum(battery_usable_mwh) AS mwh
               FROM geo_kreis_period GROUP BY ALL
           ), e AS (
               SELECT period, asset_year, count(*) AS n, count(DISTINCT storage_asset_id) AS unique_n,
                   cast(sum(usable_kwh)/1000 AS DECIMAL(24,9)) AS mwh
               FROM geo_asset_locations
               WHERE energy_status='included' AND (period='stock' OR asset_year BETWEEN 2022 AND 2026)
               GROUP BY ALL
           )
           SELECT count(*) = 6 AND bool_and(m.n=e.n AND e.n=e.unique_n AND m.mwh=e.mwh)
           FROM m JOIN e ON (m.period, m.data_year)=(e.period, e.asset_year)"""),
        ("Seven regional totals reconcile to Bavaria", """
           SELECT count(*)=7 AND sum(districts)=96 AND
               sum(pv_gross_mwp)=(SELECT pv_gross_mwp FROM geo_capacity_rollup WHERE area_ags='09') AND
               sum(pv_net_mw)=(SELECT pv_net_mw FROM geo_capacity_rollup WHERE area_ags='09') AND
               sum(battery_net_mw)=(SELECT battery_net_mw FROM geo_capacity_rollup WHERE area_ags='09') AND
               sum(battery_usable_mwh)=(SELECT battery_usable_mwh FROM geo_capacity_rollup WHERE area_ags='09')
           FROM geo_capacity_rollup WHERE area_ags<>'09'"""),
        ("Reference geometry matches the stock table's AGS", """
           SELECT count(*) = 96 FROM mart_kreis_capacity k JOIN geo_kreis d USING (kreis_ags)"""),
    ]
    for label, query in checks:
        require(con.execute(query).fetchone() == (True,), label)
    stock = select_rows(con, "SELECT * FROM mart_kreis_capacity WHERE kreis_ags='09478'")[0]
    archive = {
        "pv_registered": con.execute("SELECT count(*) FROM geo_units WHERE kreis_ags='09478' AND technology='pv'").fetchone()[0],
        "battery_registered": con.execute("SELECT count(*) FROM geo_units WHERE kreis_ags='09478' AND technology='battery'").fetchone()[0],
        "pv_active": stock["pv_units"], "battery_active": stock["battery_units"],
        "pv_active_net_mw": stock["pv_net_mw"], "battery_active_net_mw": stock["battery_net_mw"],
        "battery_active_usable_mwh": stock["battery_usable_mwh"],
    }
    independent = {
        "pv_registered": rural["pv"]["registered"], "battery_registered": rural["battery"]["registered"],
        "pv_active": rural["pv"]["active"], "battery_active": rural["battery"]["active"],
        "pv_active_net_mw": Decimal(rural["pv"]["active_net_mw"]),
        "battery_active_net_mw": Decimal(rural["battery"]["active_net_mw"]),
        "battery_active_usable_mwh": Decimal(rural["battery"]["active_usable_mwh"]),
    }
    comparison = [{"metric": key, "public_grid": independent[key], "archive": value,
                   "archive_minus_grid": value - independent[key] if value is not None else None}
                  for key, value in archive.items()]
    write_csv(output / "qa_lichtenfels_comparison.csv", comparison)
    grid_status = {
        row["MaStRNummer"]: row["BetriebsStatusName"] for row in rural_records["records"]
        if row["EnergietraegerName"] == "Solare Strahlungsenergie"
        or row.get("StromspeichertechnologieBezeichnung") == "Batterie"
    }
    registry = con.execute("""
        SELECT unit_id, technology, operating_status, in_operation FROM geo_units
        WHERE kreis_ags='09478' AND technology IN ('pv', 'battery')
    """).fetchall()
    require(len(grid_status) == sum(rural[t]["registered"] for t in ("pv", "battery")),
            "Rural public-grid IDs are not unique")
    archive_ids = {record[0] for record in registry}
    if reference_date is not None:
        overlap = grid_status.keys() & archive_ids
        require(len(overlap) >= 0.9 * len(grid_status) and len(archive_ids) == len(registry),
                "Lichtenfels archive IDs inconsistent with earlier reference")
    else:
        require(grid_status.keys() == archive_ids,
            "Lichtenfels public-grid and archive unit IDs differ")
    changed = Counter((technology, grid_status[unit], status) for unit, technology, status, active in registry
                      if unit in grid_status and active != (grid_status[unit] == "In Betrieb"))
    write_json(output / "qa_lichtenfels_id_check.json", {
        "reference_date": reference_date, "distinct_ids_in_both_sources": len(grid_status.keys() & archive_ids),
        "archive_only": len(archive_ids - grid_status.keys()), "reference_only": len(grid_status.keys() - archive_ids),
        "status_discrepancies": [{"technology": technology, "public_grid_status": grid,
                                   "archive_status_code": status, "records": count}
                                  for (technology, grid, status), count in sorted(changed.items())],
    })
    if reference_date is not None:
        return [label for label, _ in checks] + ["Lichtenfels: comparison with earlier reference, not same-day parity"]
    return [label for label, _ in checks] + ["Lichtenfels: grid and archive match by unit ID"]


def build(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    db_path = out / "bavaria_geo.duckdb"
    require(not db_path.exists(), f"Output database already exists: use a new release folder: {db_path}")
    meta = geography(args.bkg, out, args.boundary_as_of)
    catalog = catalog_check(args.units)
    unit_checks = open_json(args.units / "member_checks.json")
    asset_checks = open_json(args.assets / "member_checks.json")
    archive_keys = ("archive_url", "archive_size_bytes", "archive_etag", "zip_tail_sha256")
    require(all(unit_checks[k] == asset_checks[k] for k in archive_keys), "ZIP versions differ")
    require(f"_{args.as_of:%Y%m%d}_" in unit_checks["archive_url"], "Archive date doesn't match requested snapshot date")

    def get_files(base, manifest):
        return [(base / (Path(check["member"]).stem + ".csv")).as_posix()
                for check in manifest["checks"] if "records_written" in check]

    rural = open_json(args.rural)
    require(rural["kreis_ags"] == "09478" and rural["unmapped_target_count"] == 0, "Rural pilot unresolved")
    with duckdb.connect(str(db_path)) as con:
        con.execute("CREATE TABLE geo_parameters (as_of DATE, boundary_as_of DATE)")
        con.execute("INSERT INTO geo_parameters VALUES (?, ?)", [args.as_of, args.boundary_as_of])
        con.execute("CREATE TABLE geo_kreis AS SELECT * FROM read_csv(?, all_varchar=true)", [str(out / "dim_kreis.csv")])
        con.execute("CREATE TABLE geo_gemeinde AS SELECT * FROM read_csv(?, all_varchar=true)", [str(out / "bkg_gemeinde_kreis.csv")])
        read_table(con, "geo_units_input", get_files(args.units, unit_checks), [
            "unit_id", "state_code", "country_code", "gemeinde_ags", "operating_status", "system_status",
            "commissioned_on", "retired_on", "net_kw", "gross_kw", "storage_asset_id", "storage_type",
            "registry_district", "technology",
        ])
        read_table(con, "geo_storage_input", get_files(args.assets, asset_checks), [
            "storage_asset_id", "usable_kwh", "asset_status", "technology",
        ])
        for table, field, manifest in (
            ("geo_units_input", "unit_id", unit_checks), ("geo_storage_input", "storage_asset_id", asset_checks),
        ):
            n, nd = con.execute(f"SELECT count(*), count(DISTINCT {field}) FROM {table}").fetchone()
            expected = sum(check.get("records_written", 0) for check in manifest["checks"])
            require(n == nd == expected, f"Counts or IDs don't match in {table} ({n}, {nd}, {expected})")
        con.execute(Path(__file__).with_name("bavaria_geo.sql").read_text(encoding="utf-8"))
        tests = verify_marts(con, out, rural, open_json(args.rural_rows), getattr(args, "reference_date", None))
        queries = {
            "kreis_capacity": "SELECT * FROM mart_kreis_capacity ORDER BY kreis_ags",
            "kreis_additions_2022_2026": "SELECT * FROM mart_kreis_additions ORDER BY data_year, kreis_ags",
            "bavaria_region_capacity": "SELECT * FROM geo_capacity_rollup ORDER BY area_ags",
            "qa_mastr_mapping": "SELECT * FROM qa_mastr_mapping ORDER BY technology, in_operation DESC, mapping_status, unmatched_ags",
            "qa_battery_asset_energy": "SELECT * FROM qa_battery_asset_energy ORDER BY period, asset_year, energy_status",
            "qa_commissioning_dates": """SELECT technology, operating_status,
                count(*) AS units, count(*) FILTER (WHERE raw_commissioned_on IS NULL) AS missing,
                count(*) FILTER (WHERE raw_commissioned_on IS NOT NULL AND commissioning_date IS NULL) AS unparseable,
                count(*) FILTER (WHERE commissioning_date > p.as_of) AS future_dated
                FROM geo_units CROSS JOIN geo_parameters p GROUP BY ALL ORDER BY ALL""",
        }
        for stem, query in queries.items():
            export(con, query, out / f"{stem}.csv", "CSV, HEADER")
            if stem in {"kreis_capacity", "kreis_additions_2022_2026"}:
                export(con, query, out / f"{stem}.parquet", "PARQUET")
        summary = {
            "bavaria_stock": select_rows(con, "SELECT * FROM geo_capacity_rollup WHERE area_ags='09'")[0],
            "active_mapping": select_rows(con, """SELECT technology, sum(units) AS units,
                coalesce(sum(units) FILTER (WHERE mapping_status='matched'),0) AS matched_units,
                sum(net_mw) AS known_net_mw,
                sum(net_mw) FILTER (WHERE mapping_status<>'matched') AS unmatched_known_net_mw
                FROM qa_mastr_mapping WHERE in_operation GROUP BY ALL ORDER BY technology"""),
            "active_asset_reconciliation": select_rows(con, "SELECT * FROM qa_battery_asset_energy WHERE period='stock' ORDER BY energy_status"),
            "state_commissioning": select_rows(con, """SELECT data_year, is_year_incomplete,
                sum(pv_units) AS pv_units, sum(battery_units) AS battery_units,
                sum(pv_gross_mwp) AS pv_gross_mwp, sum(battery_net_mw) AS battery_net_mw,
                sum(battery_usable_mwh) AS battery_usable_mwh
                FROM mart_kreis_additions GROUP BY ALL ORDER BY data_year"""),
        }
        con.execute("DROP TABLE geo_units_input")
        con.execute("DROP TABLE geo_storage_input")
        con.execute("CHECKPOINT")
    write_json(out / "qa_lichtenfels_public_grid.json", rural)
    write_json(out / "mastr_units_members.json", unit_checks)
    write_json(out / "mastr_storage_asset_members.json", asset_checks)
    write_json(out / "qa_summary.json", summary)
    referenced = {p.name: {"sha256": file_sha256(p), "bytes": p.stat().st_size}
                  for p in sorted(out.iterdir()) if p.is_file()}
    write_json(out / "manifest.json", {
        "schema_version": 1, "release_id": f"bavaria-geo-{args.as_of}", "mastr_as_of": args.as_of,
        "bkg_boundary_as_of": args.boundary_as_of, "duckdb_version": duckdb.__version__,
        "bkg": {"source": BKG_PRODUCT, "licence": LICENCE, "queries": meta},
        "mastr": {**{k: unit_checks[k] for k in archive_keys}, "source": MASTR_PRODUCT,
                  "licence": LICENCE, "catalogue": catalog},
        "checks_passed": tests, "files": referenced,
    })
    print(json.dumps(summary, ensure_ascii=False, default=str, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bkg", "units", "assets", "rural", "rural-rows", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    for name in ("as-of", "boundary-as-of"):
        parser.add_argument(f"--{name}", type=date.fromisoformat, required=True)
    build(parser.parse_args())
