"""Build the Netztransparenz, SMARD and geography QA datasets for the project."""

import argparse
import calendar
from collections import Counter
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb

from download_redispatch import COLUMNS

SMARD_STATE = "https://www.smard.de/page/home/topic-article/46/222004/netzengpassmanagement-nach-energietraegern-und-bundeslaendern"
SMARD_RENEWABLES = "https://www.smard.de/page/home/topic-article/211972/213298/redispatch-mit-erneuerbaren"
SMARD_DATA = "https://www.smard.de/resource/blob/217306/-/data-csv-data.csv"
KRAFTWERK_URL = "https://www.bundesnetzagentur.de/DE/Fachthemen/ElektrizitaetundGas/Versorgungssicherheit/Erzeugungskapazitaeten/Kraftwerksliste/_DL/Kraftwerksliste_CSV.csv?__blob=publicationFile&v=11"
ZONE = ZoneInfo("Europe/Berlin")
DIRECTION = {"Wirkleistungseinspeisung reduzieren": "decrease",
             "Wirkleistungseinspeisung erhöhen": "increase"}
ENERGY = ["wind_offshore", "wind_onshore", "lignite", "solar_pv", "hard_coal", "natural_gas",
          "nuclear", "biomass", "pumped_storage", "hydro", "other_renewables", "other_conventional",
          "unknown_or_exchange"]
CHARTS = {
    "s-nepm_baet-1-2": ("DE-BY", "energy_source", "decrease", ENERGY, SMARD_STATE),
    "s-nepm_baet-2-2": ("DE-BY", "energy_source", "increase", ENERGY, SMARD_STATE),
    "s-nepm_re_eb-1-1x": ("DE", "executing_network_type", "decrease", ["transmission", "distribution"], SMARD_RENEWABLES),
    "s-nepm_re_eb-1-2x": ("DE", "causing_network_level", "decrease", ["transmission", "distribution"], SMARD_RENEWABLES),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_map(path, rows):
    require(bool(rows), f"No rows for {path.name}")
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, default=str, indent=2) + "\n", encoding="utf-8")


def local_time(source_date, hhmm, zone):
    d = datetime.strptime(source_date, "%d.%m.%Y").date()
    if hhmm == "24:00":
        d += timedelta(days=1)
        hhmm = "00:00"
    local = datetime.fromisoformat(f"{d}T{hhmm}")
    if zone not in ("CET", "CEST"):
        raise ValueError(f"Unknown source timezone {zone}")
    tz = timezone(timedelta(hours=2 if zone == "CEST" else 1))
    utc = local.replace(tzinfo=tz).astimezone(timezone.utc)
    rt = utc.astimezone(ZONE)
    return local, utc, rt.replace(tzinfo=None) == local and rt.tzname() == zone


def decimal_source(value):
    return Decimal(value.replace(".", "").replace(",", ".")) if value else None


def source_rows(raw, as_of):
    hashes, manifests, rows, coverage = Counter(), [], [], []
    for year in range(2024, as_of.year + 1):
        for month in range(1, 13):
            first = date(year, month, 1)
            if first > as_of:
                continue
            last = date(year, month, calendar.monthrange(year, month)[1])
            expected_to = min(last, as_of)
            key = first.strftime("%Y-%m")
            meta = json.loads((raw / f"{key}.json").read_text(encoding="utf-8"))
            path = raw / meta["path"]
            require(meta["requested_start"] == first.isoformat() and meta["requested_end"] == expected_to.isoformat()
                    and checksum(path) == meta["sha256"], f"Month/source hash mismatch for {key}")
            manifests.append(meta)
            retrieved_at = datetime.fromisoformat(meta["retrieved_at_utc"])
            days = set()
            count = 0
            with path.open(encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f, delimiter=";")
                require(tuple(next(reader)) == COLUMNS, f"Unexpected CSV schema for {key}")
                for fields in reader:
                    require(len(fields) == len(COLUMNS), f"Invalid CSV row in {key}/{reader.line_num}")
                    count += 1
                    (sd, st, sz, ed, et, ez, reason, direction, avg, peak, mwh,
                     instructing, requesting, affected, energy) = fields
                    local_start, utc_start, start_tz_valid = local_time(sd, st, sz)
                    local_end, utc_end, end_tz_valid = local_time(ed, et, ez)
                    require(first <= local_start.date() <= expected_to, "Row start outside requested month window")
                    days.add(local_start.date())
                    digest = hashlib.sha256(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
                    hashes[digest] += 1
                    rows.append({
                        "record_key": f"{key}:{reader.line_num}", "publication_month": key,
                        "source_line": reader.line_num, "source_fingerprint": digest,
                        "repeat_of_exact_row": hashes[digest] > 1, "start_source": f"{sd} {st}",
                        "end_source": f"{ed} {et}", "start_zone": sz, "end_zone": ez,
                        "start_local": local_start, "end_local": local_end,
                        "start_utc": utc_start, "end_utc": utc_end,
                        "start_after_export_utc": utc_start > retrieved_at, "end_after_export_utc": utc_end > retrieved_at,
                        "editorial_timezone_matches_berlin": start_tz_valid and end_tz_valid,
                        "end_after_start": utc_end > utc_start, "end_after_requested_window": local_end.date() > expected_to,
                        "category": reason, "direction": DIRECTION[direction], "published_direction": direction,
                        "avg_mw": decimal_source(avg), "peak_mw": decimal_source(peak), "work_mwh": decimal_source(mwh),
                        "instructing_tso": instructing, "requesting_tso_as_published": requesting,
                        "affected_plant": affected, "primary_energy_group": energy or None,
                    })
            require(count == meta["rows"], f"CSV count differs from download manifest for {key}")
            span = (expected_to - first).days + 1
            missing = [(first + timedelta(days=i)).isoformat() for i in range(span)
                       if first + timedelta(days=i) not in days]
            coverage.append({
                "publication_month": key, "requested_from": first, "requested_to": expected_to,
                "calendar_window": "whole_month" if last == expected_to else "partial_month",
                "source_status": meta["status"], "requested_days": span, "days_with_starts": len(days),
                "days_without_starts": "|".join(missing), "published_rows": count,
                "first_observed_start_day": min(days, default=None), "last_observed_start_day": max(days, default=None),
                "source_sha256": meta["sha256"], "retrieved_at_utc": meta["retrieved_at_utc"],
            })
    return rows, coverage, manifests


def smard_rows(path, as_of):
    values = {}
    # Use one complete pair of national charts per vintage. Never splice old rows.
    with path.open(encoding="utf-8-sig", newline="") as f:
        ids = {row[0] for row in csv.reader(f, delimiter=";") if row}
    national = [k for k in CHARTS if k.endswith("x")]
    current = {k[:-1]: k for k in national}
    use_current = bool(ids.intersection(current))
    require(all(k in ids for k in (current if use_current else national)), "Incomplete SMARD chart pair")
    names = {k: k for k in CHARTS if not use_current or k not in national}
    if use_current:
        names.update(current)
    with path.open(encoding="utf-8-sig", newline="") as f:
        for record in csv.reader(f, delimiter=";"):
            if not record or record[0] not in names:
                continue
            series = names[record[0]]
            key = date.fromisoformat(record[1])
            require(key.day == 1, "SMARD monthly date is not first day of month")
            if not date(2024, 1, 1) <= key <= as_of:
                continue
            measures = record[2:]
            length = len(CHARTS[series][3])
            require(0 < len(measures) <= length and (series, key) not in values, f"Unexpected SMARD CSV shape {series}/{key}")
            values[series, key] = measures + [""] * (length - len(measures))
    result = []
    for (series, month), measures in sorted(values.items()):
        region, dimension, direction, labels, source = CHARTS[series]
        for label, amount in zip(labels, measures):
            gwh = Decimal(amount) if amount else None
            result.append({"publication_month": month.strftime("%Y-%m"), "region": region,
                           "breakdown": dimension, "category": label, "direction": direction,
                           "series_id": series[:-1] if use_current and series in national else series, "published_gwh": gwh, "converted_mwh": gwh * 1000 if gwh is not None else None,
                           "value_status": "published" if gwh is not None else "blank_in_source", "source_page": source})
    require({row["series_id"] for row in result} == set(names), "SMARD input series missing")
    return result


def verified_bridge(path, bkg, registry):
    locality = {row["gemeinde_ags"]: row for row in read_csv(bkg)}
    with registry.open(encoding="cp1252", newline="") as f:
        ids = {fields[0]: fields[3] for fields in csv.reader(f, delimiter=";") if fields and fields[0].startswith("SEE")}
    anchors = {}
    for row in read_csv(path):
        municipality = row["municipality_ags"]
        name = row["affected_plant"]
        require(municipality in locality and name not in anchors, f"Invalid bridge key for {name}")
        require(all(ids.get(i) == "Bayern" for i in row["reference_mastr_ids"].split("|")),
                f"Power plant ID missing or outside Bavaria for {name}")
        row["plant_kreis_ags"] = locality[municipality]["kreis_ags"]
        row["municipality_name"] = locality[municipality]["gemeinde_name"]
        anchors[name] = row
    return anchors


def geo_classification(row, bridge):
    label = row["affected_plant"]
    if label in bridge:
        district = bridge[label]["plant_kreis_ags"]
        return "curated_named_plant", "DE-BY", district
    if label == "EE Bayern":
        return "explicit_bavaria_aggregate", "DE-BY", None
    if label.startswith("BAG NWAK-Cluster "):
        return "bayernwerk_cluster_extent_unverified", None, None
    if label == "Börse":
        return "market_exchange_no_plant", None, None
    return "unresolved", None, None


def copy_query(con, query, path, format_name):
    quoted = path.as_posix().replace("'", "''")
    con.execute(f"COPY ({query}) TO '{quoted}' (FORMAT {format_name})")


def build(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "redispatch.duckdb").exists(), "Choose a new release folder")
    all_rows, coverage, source_manifest = source_rows(args.raw, args.as_of)
    aggregates = smard_rows(args.smard, args.as_of)
    bridge = verified_bridge(args.bridge, args.bkg, args.registry)
    for row in all_rows:
        row["geo_status"], row["plant_region"], row["plant_kreis_ags"] = geo_classification(row, bridge)
        row["congestion_kreis_ags"] = None
    write_map(out / "plant_bridge_verified.csv", list(bridge.values()))
    write_map(out / "monthly_coverage.csv", coverage)
    write_map(out / "smard_official_monthly.csv", aggregates)
    write_json(out / "netztransparenz_source_manifest.json", source_manifest)
    normalized = out / "normalized_staging.csv"
    write_map(normalized, all_rows)
    with duckdb.connect(str(out / "redispatch.duckdb")) as con:
        con.execute("""
            CREATE TABLE fct_netztransparenz_row AS
            SELECT * REPLACE (
                cast(work_mwh AS DECIMAL(20,6)) AS work_mwh, cast(avg_mw AS DECIMAL(20,6)) AS avg_mw,
                cast(peak_mw AS DECIMAL(20,6)) AS peak_mw
            ) FROM read_csv(?, types={'plant_kreis_ags':'VARCHAR','congestion_kreis_ags':'VARCHAR',
                'plant_region':'VARCHAR','start_local':'TIMESTAMP','end_local':'TIMESTAMP',
                'start_utc':'TIMESTAMPTZ','end_utc':'TIMESTAMPTZ'})
        """, [str(normalized)])
        con.execute("CREATE TABLE monthly_coverage AS SELECT * FROM read_csv(?)", [str(out / "monthly_coverage.csv")])
        con.execute("""CREATE TABLE smard_official_monthly AS SELECT * REPLACE
                        (cast(published_gwh AS DECIMAL(20,6)) AS published_gwh,
                         cast(converted_mwh AS DECIMAL(20,6)) AS converted_mwh) FROM read_csv(?)""",
                    [str(out / "smard_official_monthly.csv")])
        con.execute("CREATE TABLE plant_bridge_verified AS SELECT * FROM read_csv(?, all_varchar=true)",
                    [str(out / "plant_bridge_verified.csv")])
        con.execute("SET TimeZone='UTC'")
        marts = {
            "netztransparenz_monthly": """SELECT publication_month, direction, category, primary_energy_group,
                   instructing_tso, count(*) AS published_rows,
                   count(*) FILTER (WHERE repeat_of_exact_row) AS repeated_rows,
                   sum(work_mwh) AS published_work_mwh,
                   sum(work_mwh) FILTER (WHERE NOT repeat_of_exact_row) AS work_mwh_excluding_exact_repeats
                   FROM fct_netztransparenz_row GROUP BY ALL""",
            "geo_coverage_by_year": """SELECT left(publication_month,4) AS year, geo_status, direction, primary_energy_group,
                   count(*) AS published_rows, sum(work_mwh) AS published_work_mwh
                   FROM fct_netztransparenz_row GROUP BY ALL""",
            "named_plant_kreis_monthly_pilot": """SELECT publication_month, plant_kreis_ags,
                   'affected_plant' AS geography_role, direction, category, count(*) AS published_rows,
                   sum(work_mwh) AS published_work_mwh,
                   sum(work_mwh) FILTER (WHERE NOT repeat_of_exact_row) AS work_mwh_excluding_exact_repeats
                   FROM fct_netztransparenz_row WHERE geo_status='curated_named_plant' GROUP BY ALL""",
            "geo_coverage_by_label": """SELECT affected_plant, geo_status, plant_region, plant_kreis_ags,
                   primary_energy_group, count(*) AS published_rows, sum(work_mwh) AS published_work_mwh
                   FROM fct_netztransparenz_row GROUP BY ALL""",
        }
        for table, query in marts.items():
            con.execute(f"CREATE TABLE {table} AS {query}")
            copy_query(con, f"SELECT * FROM {table} ORDER BY ALL", out / f"{table}.csv", "CSV, HEADER")
        copy_query(con, "SELECT * FROM fct_netztransparenz_row ORDER BY publication_month, source_line",
                   out / "netztransparenz_rows.parquet", "PARQUET")
        checks = con.execute("""SELECT count(*) AS rows, count(DISTINCT record_key) AS unique_line_keys,
            count(*) FILTER (WHERE repeat_of_exact_row) AS extra_exact_rows,
            count(*) FILTER (WHERE NOT editorial_timezone_matches_berlin) AS timezone_mismatches,
            count(*) FILTER (WHERE NOT end_after_start) AS nonpositive_duration,
            count(*) FILTER (WHERE end_after_requested_window) AS rows_ending_after_window,
            count(*) FILTER (WHERE start_after_export_utc) AS starts_after_export,
            count(*) FILTER (WHERE end_after_export_utc) AS ends_after_export,
            count(*) FILTER (WHERE work_mwh IS NULL) AS missing_mwh,
            count(*) FILTER (WHERE work_mwh < 0) AS negative_mwh,
            count(*) FILTER (WHERE avg_mw > peak_mw) AS mean_above_peak,
            count(*) FILTER (WHERE primary_energy_group IS NULL) AS missing_primary_energy,
            count(*) FILTER (WHERE plant_kreis_ags IS NOT NULL) AS mapped_plant_rows,
            count(*) FILTER (WHERE congestion_kreis_ags IS NOT NULL) AS mapped_congestion_rows,
            count(*) FILTER (WHERE primary_energy_group='Erneuerbar') AS published_renewable_rows,
            count(*) FILTER (WHERE primary_energy_group='Erneuerbar' AND plant_kreis_ags IS NOT NULL) AS mapped_renewable_rows
            FROM fct_netztransparenz_row""")
        stats = dict(zip([x[0] for x in checks.description], checks.fetchone()))
        require(stats["rows"] == stats["unique_line_keys"] == len(all_rows) == sum(r["published_rows"] for r in coverage),
                "Published/source line counts do not reconcile")
        require(con.execute("""SELECT (sum(published_rows),sum(published_work_mwh))
                         =(SELECT (count(*),sum(work_mwh)) FROM fct_netztransparenz_row)
                         FROM netztransparenz_monthly""").fetchone()[0], "Monthly MWh do not reconcile")
        require(stats["mapped_plant_rows"] > 0 and not stats["mapped_congestion_rows"], "Unexpected spatial coverage")
        con.execute("CHECKPOINT")
    normalized.unlink()
    stats["year_rows"] = dict(sorted(Counter(row["publication_month"][:4] for row in all_rows).items()))
    stats["geo_statuses"] = dict(Counter(row["geo_status"] for row in all_rows))
    stats["smard_periods"] = {series: sorted({row["publication_month"] for row in aggregates if row["series_id"] == series})
                              for series in sorted({r["series_id"] for r in aggregates})}
    write_json(out / "qa_summary.json", stats)
    write_json(out / "release_manifest.json", {
        "release_as_of": args.as_of, "schema_version": 1,
        "smard": {"chart_data_url": SMARD_DATA, "source_sha256": checksum(args.smard), "licence": "CC BY 4.0",
                  "attribution": "Bundesnetzagentur | SMARD.de"},
        "power_plant_list": {"source": KRAFTWERK_URL, "source_sha256": checksum(args.registry), "as_of": "2026-11-05"},
        "bkg_municipal_bridge_sha256": checksum(args.bkg), "manual_alias_bridge_sha256": checksum(args.bridge),
        "files": {p.name: {"sha256": checksum(p), "bytes": p.stat().st_size} for p in sorted(out.iterdir()) if p.is_file()},
    })
    print(json.dumps({k: v for k, v in stats.items() if k != "smard_periods"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("raw", "smard", "bkg", "registry", "bridge", "output"):
        p.add_argument(f"--{name}", type=Path, required=True)
    p.add_argument("--as-of", type=date.fromisoformat, required=True)
    build(p.parse_args())
