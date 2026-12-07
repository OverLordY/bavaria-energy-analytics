"""Reproduce the 2022–2025 PV-versus-PV-plus-battery screening using archived sources."""

import argparse
from collections import Counter
import csv
from dataclasses import replace
from datetime import datetime, timedelta, UTC
import hashlib
import json
import math
from pathlib import Path

import duckdb

from bankability_dispatch import BERLIN, EPS, Interval, Settings, calibrate, manual_control, require, simulate

YEARS = {2022: 8760, 2023: 8760, 2024: 8784, 2025: 8760}
ROLES = {2022: "stress", 2023: "calibration", 2024: "evaluation", 2025: "evaluation"}


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_rows(path, records):
    items = iter(records)
    first = next(items)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, first, lineterminator="\n")
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(items)


def pvgis_file(path, year, capacity, sample_offset):
    meta = load_json(path.with_suffix(".source.json"))
    require(meta["sha256"] == sha(path) and meta["rows"] == YEARS[year], f"{path.name}: source digest or coverage mismatch")
    default_start = datetime(year, 1, 1, tzinfo=BERLIN).astimezone(UTC)
    default_end = default_start + timedelta(hours=YEARS[year])
    require(datetime.fromisoformat(meta["utc_first"]) == default_start
            and datetime.fromisoformat(meta["utc_end_exclusive"]) == default_end, f"{path.name}: wrong bounds")
    result = {}
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        for index, row in enumerate(csv.DictReader(file)):
            stamp = datetime.fromisoformat(row["Time"]).replace(tzinfo=UTC)
            hour = default_start + timedelta(hours=index)
            offset = (stamp - hour).total_seconds()
            require(abs(offset - sample_offset) < 0.1, f"{path.name}: unexpected timestamp {stamp}")
            require(row["Peak Power Unit"] == "kWp" and float(row["Peak Power"]) == capacity * 1000,
                    f"{path.name}: unexpected PV nameplate")
            value = float(row["Power"] or "NaN") / 1e6
            require(not math.isfinite(value) or 0 <= value <= capacity * 1.5, f"{path.name}: invalid PV power")
            result[hour] = stamp, value
    require(len(result) == YEARS[year], f"{path.name}: actual timestamp coverage mismatch")
    return result, meta


def read_inputs(market_db, pvgis, capacity):
    pv, gap_log, provenance = {}, [], []
    for year in YEARS:
        primary, primary_meta = pvgis_file(pvgis / f"pvgis6_{year}.csv", year, capacity, 649.008)
        fallback, fallback_meta = pvgis_file(pvgis / f"pvgis6_era5_{year}.csv", year, capacity, 1800)
        provenance += [primary_meta, fallback_meta]
        require(primary.keys() == fallback.keys(), f"Different grids in {year}")
        for hour, (stamp, value) in primary.items():
            source = "PVGIS_SARAH3"
            if not math.isfinite(value):
                original_time = stamp
                stamp, value = fallback[hour]
                require(math.isfinite(value), f"Both PVGIS series missing at {hour}")
                source = "ERA5_fill"
                gap_log.append({"start_utc": hour.isoformat(), "market_year": year,
                                "sarah3_source_time": original_time.isoformat(), "era5_source_time": stamp.isoformat(),
                                "era5_estimate_mwh": value})
            pv[hour] = stamp, value, source
    require(bool(gap_log), "No filled hours in this released vintage")

    with duckdb.connect(str(market_db), read_only=True) as db:
        data = db.execute("""SELECT start_utc, end_utc, price_eur_mwh, price_basis, market_year,
             market_date, utc_offset_minutes FROM market.mart_market_hour
             WHERE market_year BETWEEN 2022 AND 2025 ORDER BY start_utc""").fetchall()
    require(len(data) == sum(YEARS.values()), "SMARD row count incorrect")
    result, basis, day_counts = [], Counter(), Counter()
    for utc_start, utc_end, price, price_basis, market_year, market_date, local_offset in data:
        stamp = utc_start.replace(tzinfo=UTC)
        local = stamp.astimezone(BERLIN)
        require(utc_end - utc_start == timedelta(hours=1) and price is not None, "Price or interval duration missing")
        require(local.date() == market_date and local.year == market_year
                and local.utcoffset().total_seconds() / 60 == local_offset, "Berlin calendar mismatch")
        if result:
            require(stamp - result[-1].start == timedelta(hours=1), "SMARD hourly key has a gap or duplicate")
        pv_time, pv_mwh, pv_source = pv.pop(stamp)
        result.append(Interval(stamp, float(price), price_basis, pv_mwh, pv_source, pv_time))
        basis[price_basis] += 1
        day_counts[local.date()] += 1
    require(not pv and Counter(x.local.year for x in result) == YEARS, "Market and PV intervals did not reconcile")
    day_lengths = Counter(day_counts.values())
    require(day_lengths == {23: 4, 24: 1453, 25: 4}, "Unexpected Berlin daylight saving coverage")
    return result, gap_log, provenance, basis, day_lengths


def scenarios(s):
    one_way = {
        "PV profile scale": ("projection_scale", (0.9, 1.1)),
        "Day-ahead price scale": ("price_scale", (0.8, 1.2)),
        "Assumed grid curtailment": ("curtailment", (0.05, 0.10)),
        "Export connection MW": ("export_mw", (3, 5)),
        "Battery CAPEX EUR/kWh": ("battery_capex_per_kwh", (400, 600)),
        "Battery AC round-trip efficiency": ("efficiency", (0.80, 0.90)),
        "Battery wear EUR per discharged MWh": ("wear_per_mwh", (0, 15)),
        "Battery fixed OPEX EUR/year": ("battery_opex_year", (15000, 45000)),
        "Incremental grid connection CAPEX EUR": ("incremental_grid_capex", (150000,)),
    }
    yield "base", "Base", "base", None, s
    for label, (field, values) in one_way.items():
        for value in values:
            yield f"{field}_{value}", label, "one_factor", value, replace(s, **{field: value})
    yield "downside", "Illustrative downside", "combined", None, replace(
        s, projection_scale=0.9, price_scale=0.8, efficiency=0.80, curtailment=0.1,
        battery_capex_per_kwh=600, battery_opex_year=45000, wear_per_mwh=15, incremental_grid_capex=150000)
    yield "upside", "Illustrative upside", "combined", None, replace(
        s, projection_scale=1.1, price_scale=1.2, efficiency=0.90,
        battery_capex_per_kwh=400, battery_opex_year=15000, wear_per_mwh=0)


def sensitivity(evaluation, s, hurdle):
    for case, parameter, case_type, value, assumptions in scenarios(s):
        total, discharge, losses, merchant_delta, wear = 0.0, 0.0, 0.0, 0.0, 0.0
        base = simulate(evaluation, assumptions, hurdle, False)
        hybrid = simulate(evaluation, assumptions, hurdle, True)
        for a,b in zip(base, hybrid, strict=True):
            merchant_delta += b["pv_revenue_eur"]+b["battery_revenue_eur"]-a["pv_revenue_eur"]
            discharge += b["battery_discharge_mwh"]
            losses += b["battery_losses_mwh"]
            wear += b["battery_wear_eur"]
            total += b["pv_potential_mwh"]
        marginal_opex = merchant_delta / 2 - wear / 2 - assumptions.battery_opex_year
        annual_capital = assumptions.upfront_battery_eur * assumptions.recovery_factor
        yield {
            "case_id": case, "parameter": parameter, "case_type": case_type, "changed_value": value,
            "pv_scale": assumptions.projection_scale, "price_scale": assumptions.price_scale,
            "curtailment_fraction": assumptions.curtailment, "export_mw": assumptions.export_mw,
            "battery_efficiency": assumptions.efficiency, "battery_capex_per_kwh": assumptions.battery_capex_per_kwh,
            "incremental_grid_capex_eur": assumptions.incremental_grid_capex,
            "battery_fixed_opex_eur_year": assumptions.battery_opex_year, "wear_eur_mwh": assumptions.wear_per_mwh,
            "average_annual_pv_mwh": total / 2, "average_annual_discharge_mwh": discharge / 2,
            "average_annual_losses_mwh": losses / 2, "average_annual_gross_revenue_delta_eur": merchant_delta / 2,
            "average_annual_wear_cost_eur": wear / 2, "average_annual_operating_delta_eur": marginal_opex,
            "annual_incremental_capital_recovery_eur": annual_capital,
            "average_annual_after_capital_delta_eur": marginal_opex - annual_capital,
        }


def copied(db, query, path, format_name):
    quoted = path.as_posix().replace("'", "''")
    db.execute(f"COPY ({query}) TO '{quoted}' (FORMAT {format_name})")


def select_rows(db, sql):
    cur = db.execute(sql)
    names = [c[0] for c in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def check_facts(db):
    cur = db.execute("""
        SELECT count(*) AS intervals,
            count(DISTINCT (scenario, start_utc)) AS distinct_intervals,
            max(abs(pv_potential_mwh - inverter_clipping_mwh - assumed_network_curtailment_mwh
                - pv_direct_export_mwh - pv_battery_charge_mwh - connection_spill_mwh - voluntary_price_curtailment_mwh))
                AS max_pv_balance_error_mwh,
            max(abs(pv_battery_charge_mwh - battery_discharge_mwh - soc_end_mwh + soc_start_mwh - battery_losses_mwh))
                AS max_battery_balance_error_mwh,
            max(abs(pv_charge_without_displacing_sales_mwh + pv_charge_displacing_sales_mwh - pv_battery_charge_mwh))
                AS max_charge_split_error_mwh,
            max(total_export_mwh) AS maximum_export_mwh_per_hour,
            max(battery_discharge_mwh) AS maximum_discharge_mwh_per_hour,
            max(pv_battery_charge_mwh) AS maximum_charge_mwh_per_hour,
            min(soc_end_mwh) AS minimum_soc, max(soc_end_mwh) AS maximum_soc,
            count(*) FILTER (WHERE pv_battery_charge_mwh > 0 AND battery_discharge_mwh > 0) AS concurrent_battery_intervals,
            count(*) FILTER (WHERE battery_grid_import_mwh <> 0) AS grid_charge_intervals,
            count(*) FILTER (WHERE pv_charge_without_displacing_sales_mwh < -0.00000001
                                OR pv_charge_displacing_sales_mwh < -0.00000001) AS invalid_charge_split_intervals,
            count(*) FILTER (WHERE price_eur_mwh <= 0 AND total_export_mwh > 0.00000001) AS nonpositive_price_export_intervals,
            max(abs(soc_end_mwh)) FILTER (WHERE substring(start_local,12,2)='23') AS maximum_terminal_soc
        FROM fct_scenario_interval""")
    stats = dict(zip([r[0] for r in cur.description], cur.fetchone()))
    require(stats["intervals"] == stats["distinct_intervals"] == 2 * sum(YEARS.values()), "Fact key coverage mismatch")
    require(max(stats[k] for k in ("max_pv_balance_error_mwh", "max_battery_balance_error_mwh",
                                  "max_charge_split_error_mwh", "maximum_terminal_soc")) < EPS, "Energy tests failed")
    require(stats["concurrent_battery_intervals"] == stats["grid_charge_intervals"]
            == stats["invalid_charge_split_intervals"] == stats["nonpositive_price_export_intervals"] == 0,
            "Operational tests failed")
    require(db.execute("""SELECT count(*)=0 FROM fct_scenario_interval a JOIN fct_scenario_interval b USING (start_utc)
        WHERE a.scenario='pv_only' AND b.scenario='pv_battery' AND
        (a.pv_potential_mwh <> b.pv_potential_mwh OR a.price_eur_mwh <> b.price_eur_mwh)""").fetchone()[0],
        "Scenarios did not share input hourly data")
    require(db.execute("""SELECT max(abs(delta_operating_eur - (delta_direct_pv_revenue_eur + battery_revenue_eur
           - grid_charge_cost_eur - battery_wear_eur - battery_fixed_opex_eur))) < 0.000001 FROM mart_battery_incremental""").fetchone()[0],
        "Financial reconciliation failed")
    return stats


def build(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not list(out.iterdir()), "Specify a new, empty release folder")
    config = load_json(args.assumptions)
    s = Settings.from_inputs(config)
    intervals, gaps, pv_sources, price_basis, calendar = read_inputs(args.market_db, args.pvgis, s.pv_mwp)
    hurdle, calibration = calibrate(intervals, s)
    hand = manual_control(s)
    output_fact = out / "scenario_intervals.csv"
    write_rows(output_fact, (row for flag in (False, True) for row in simulate(intervals,s,hurdle,flag)))
    write_rows(out / "pvgis_gap_fill.csv", gaps)
    write_rows(out / "manual_control.csv", hand)
    evaluation = [x for x in intervals if ROLES[x.local.year] == "evaluation"]
    write_rows(out / "sensitivity_2024_2025.csv", sensitivity(evaluation,s,hurdle))

    with duckdb.connect(str(out / "bankability.duckdb")) as db:
        db.execute("""CREATE TABLE fct_scenario_interval AS
            SELECT * FROM read_csv(?, header=true, types={'start_utc':'TIMESTAMPTZ','start_local':'VARCHAR',
                'pv_source_time_utc':'TIMESTAMPTZ'})""", [str(output_fact)])
        db.execute("""CREATE TABLE dim_scenario (scenario VARCHAR, pv_capex_eur DOUBLE, pv_fixed_opex_eur_year DOUBLE,
                   battery_capex_eur DOUBLE, incremental_grid_capex_eur DOUBLE, battery_fixed_opex_eur_year DOUBLE,
                   battery_capital_recovery_eur_year DOUBLE)""")
        db.executemany("INSERT INTO dim_scenario VALUES (?,?,?,?,?,?,?)", [
            ("pv_only", 1000*s.pv_mwp*s.pv_capex_per_kwp, 1000*s.pv_mwp*s.pv_opex_per_kwp, 0, 0, 0, 0),
            ("pv_battery", 1000*s.pv_mwp*s.pv_capex_per_kwp, 1000*s.pv_mwp*s.pv_opex_per_kwp,
             s.upfront_battery_eur-s.incremental_grid_capex, s.incremental_grid_capex, s.battery_opex_year,
             s.upfront_battery_eur*s.recovery_factor),
        ])
        db.execute("CREATE TABLE dim_year (market_year INTEGER, year_role VARCHAR, hours_year INTEGER)")
        db.executemany("INSERT INTO dim_year VALUES (?,?,?)", [(y, ROLES[y], hrs) for y,hrs in YEARS.items()])
        db.execute(Path(__file__).with_name("bankability_tables.sql").read_text(encoding="utf-8"))
        db.execute("CREATE TABLE mart_finance_sensitivity AS SELECT * FROM read_csv(?)",
                   [str(out / "sensitivity_2024_2025.csv")])
        stats = check_facts(db)
        require(stats["maximum_export_mwh_per_hour"] <= s.export_mw + EPS and stats["minimum_soc"] >= -EPS
                and stats["maximum_soc"] <= s.capacity_mwh + EPS, "Fact operating bounds failed")
        for table, filename, order in (
            ("dim_scenario","scenario_parameters","scenario"),
            ("mart_finance_month","monthly_cash_flow","market_month, scenario"),
            ("mart_finance_year","annual_cash_flow","market_year, scenario"),
            ("mart_battery_incremental","annual_comparison","market_year"),
            ("mart_finance_evaluation","evaluation_2024_2025","first_year"),
            ("mart_finance_sensitivity","sensitivity_2024_2025","case_id"),
        ):
            query = f"SELECT * FROM {table} ORDER BY {order}"
            if filename != "sensitivity_2024_2025":
                copied(db, query, out/f"{filename}.csv", "CSV, HEADER")
            copied(db, query, out/f"{filename}.parquet", "PARQUET")
        copied(db, "SELECT * FROM fct_scenario_interval ORDER BY scenario,start_utc",
               out/"scenario_intervals.parquet", "PARQUET")
        annual = select_rows(db, "SELECT * FROM mart_battery_incremental ORDER BY market_year")
        base = select_rows(db, "SELECT * FROM mart_finance_evaluation")[0]
        sensitivity_base = select_rows(db, "SELECT * FROM mart_finance_sensitivity WHERE case_id='base'")[0]
        require(abs(base["annual_mean_delta_operating_eur"]-sensitivity_base["average_annual_operating_delta_eur"]) < 1e-6,
                "Sensitivity base and SQL results differ")
        db.execute("CHECKPOINT")

    # The input CSV is a temporary bridge to the DuckDB hourly fact. The final
    # fact is materialized in both DuckDB and Parquet.
    output_fact.unlink()
    stats.update({"source_hours_by_year": YEARS, "price_basis_rows": dict(price_basis),
                  "berlin_days_by_hour_count": dict(calendar), "pv_era5_fills": dict(Counter(x["market_year"] for x in gaps)),
                  "manual_control": "passed", "evaluation_sample": "passed"})
    write_json(out/"quality.json", stats)
    write_json(out/"assumptions.json", {**config, "derived": {
        "charge_efficiency": s.eta, "discharge_efficiency": s.eta, "calibration": calibration,
        "fixed_hurdle_eur_per_charge_mwh": hurdle, "daily_max_soc_mwh": s.daily_soc_limit,
        "annual_battery_capital_recovery_eur": s.upfront_battery_eur*s.recovery_factor,
        "breakeven_incremental_upfront_capex_eur": max(0,base["annual_mean_delta_operating_eur"])/s.recovery_factor,
    }})
    write_json(out/"source_manifest.json", {
        "release": f"bankability-{config['version']}-{config['vintage']}",
        "market_database_sha256": sha(args.market_db), "market_zone": "DE-LU", "resolution_minutes": 60,
        "pvgis_api": "https://photovoltaic-geographic-information-system.ec.europa.eu/api/v6/docs",
        "pvgis_primary_and_fallback_files": pv_sources,
        "output_hashes": {p.name: sha(p) for p in sorted(out.iterdir()) if p.is_file()},
    })
    print(json.dumps({"annual": annual, "evaluation": base, "quality": stats}, indent=2, default=str))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("market-db", "pvgis", "assumptions", "output"):
        p.add_argument(f"--{name}", type=Path, required=True)
    build(p.parse_args())
