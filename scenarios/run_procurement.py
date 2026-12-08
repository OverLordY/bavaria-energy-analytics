"""Replay spot, physical baseload PPA and flexible demand on the same hourly market."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, UTC
import hashlib
from itertools import groupby
import json
import math
from pathlib import Path
from statistics import quantiles
from zoneinfo import ZoneInfo

import duckdb

from year_window import DEFAULT_END_YEAR, YEAR_CLOSE, day_durations, scenario_window, start_of_year
SCENARIOS = ("spot", "ppa", "spot_flex")
EPS = 1e-8


def require(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class Hour:
    utc: datetime
    local: datetime
    price: float
    basis: str
    baseline: float


@dataclass(frozen=True)
class Flex:
    donor_start_hour: int
    donor_end_hour: int
    receiver_start_hour: int
    receiver_end_hour: int
    donor_max_mw: float
    receiver_max_mw: float
    shift_max_mwh_per_day: float
    marginal_cost_eur_mwh: float
    positive_best_net_spread_quantile: float
    import_limit: float


@dataclass(frozen=True)
class Ppa:
    block_mw: float
    strike_eur_mwh: float
    fee_eur_mwh: float

    @property
    def delivered_rate(self):
        return self.strike_eur_mwh + self.fee_eur_mwh


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def json_out(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def rows_out(path, rows):
    iterator = iter(rows)
    first = next(iterator)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, first)
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(iterator)


def read_prices(path, zone, plant, years):
    with duckdb.connect(str(path), read_only=True) as db:
        data = db.execute("""
            SELECT start_utc, end_utc, market_date, market_year, utc_offset_minutes,
                price_eur_mwh, price_basis
            FROM market.mart_market_hour WHERE market_year BETWEEN ? AND ? ORDER BY start_utc
        """, [min(years), max(years)]).fetchall()

    hours = []
    for raw_utc, end, date, year, offset, price, basis in data:
        utc = raw_utc.replace(tzinfo=UTC)
        local = utc.astimezone(zone)
        require(end - raw_utc == timedelta(hours=1) and price is not None and math.isfinite(price),
                f"Invalid price interval {utc}")
        require(not hours or utc - hours[-1].utc == timedelta(hours=1), f"Missing or duplicate hour at {utc}")
        require((local.date(), local.year, local.utcoffset().total_seconds() / 60) == (date, year, offset),
                f"Calendar inconsistency at {utc}")
        is_production_shift = local.weekday() < 5 and plant["weekday_start_hour"] <= local.hour < plant["weekday_end_hour"]
        demand = plant["base_mw"] + plant["weekday_extra_mw"] * is_production_shift
        hours.append(Hour(utc, local, float(price), basis, demand))

    require(Counter(h.local.year for h in hours) == years
            and hours[0].utc == start_of_year(min(years)), "Market history does not cover the requested complete years")
    switch = datetime(2025, 10, 1, tzinfo=zone).astimezone(UTC)
    require(all(hour.basis == ("smard_hourly" if hour.utc < switch else "mean_of_4_quarters") for hour in hours),
            "Unexpected price resolution mix")
    return hours


def check_bankability(path, hours):
    with duckdb.connect(str(path), read_only=True) as db:
        bank = db.execute("""
            SELECT start_utc AT TIME ZONE 'UTC', price_eur_mwh, price_basis
            FROM fct_scenario_interval WHERE scenario='pv_only' ORDER BY start_utc
        """).fetchall()
    require(len(bank) == len(hours), "Different hourly coverage from the bankability release")
    for h, (utc, price, basis) in zip(hours, bank):
        require((h.utc.replace(tzinfo=None), h.price, h.basis) == (utc, price, basis),
                f"Price differs from the bankability release at {h.utc}")


def calendar_days(hours):
    return [(date, list(items)) for date, items in groupby(hours, key=lambda h: h.local.date())]


def ordered_slots(hours, f):
    if hours[0].local.weekday() >= 5:
        return [], []
    donors = [h for h in hours if f.donor_start_hour <= h.local.hour < f.donor_end_hour]
    receivers = [h for h in hours if f.receiver_start_hour <= h.local.hour < f.receiver_end_hour
                 and f.import_limit - h.baseline > EPS]
    donors.sort(key=lambda h: (-h.price, h.utc))
    receivers.sort(key=lambda h: (h.price, h.utc))
    return donors, receivers


def calibrate(days, f):
    best = []
    eligible_days = 0
    for _, hours in days:
        donors, receivers = ordered_slots(hours, f)
        if donors and receivers:
            eligible_days += 1
            margin = donors[0].price - receivers[0].price - f.marginal_cost_eur_mwh
            if margin > 0:
                best.append(margin)
    require(len(best) >= 2, "Insufficient positive spreads for calibration")
    percentile = round(f.positive_best_net_spread_quantile * 100)
    require(0 < percentile < 100 and percentile / 100 == f.positive_best_net_spread_quantile,
            "Calibration quantile must be a whole percentile")
    hurdle = quantiles(best, n=100, method="inclusive")[percentile - 1]
    return {"days": len(days), "eligible_weekdays": eligible_days, "positive_days": len(best),
            "minimum_net_spread_eur_mwh": hurdle}


def transfers(hours, f, hurdle):
    donors, receivers = ordered_slots(hours, f)
    budgets = [min(f.donor_max_mw, h.baseline) for h in donors]
    headroom = [min(f.receiver_max_mw, f.import_limit - h.baseline) for h in receivers]
    remaining = f.shift_max_mwh_per_day
    d = r = 0
    while d < len(donors) and r < len(receivers) and remaining > EPS:
        origin, target = donors[d], receivers[r]
        spread = origin.price - target.price
        if spread - f.marginal_cost_eur_mwh + EPS < hurdle:
            break
        amount = min(budgets[d], headroom[r], remaining)
        yield origin, target, amount
        budgets[d] -= amount
        headroom[r] -= amount
        remaining -= amount
        d += budgets[d] < EPS
        r += headroom[r] < EPS


def dispatch(days, roles, ppa, f, hurdle):
    for date, hours in days:
        incoming, outgoing = Counter(), Counter()
        for donor, receiver, amount in transfers(hours, f, hurdle):
            incoming[receiver.utc] += amount
            outgoing[donor.utc] += amount
        require(abs(sum(incoming.values()) - sum(outgoing.values())) < EPS,
                f"Unbalanced flexible demand on {date}")
        for h in hours:
            for scenario in SCENARIOS:
                extra = incoming[h.utc] if scenario == "spot_flex" else 0
                reduced = outgoing[h.utc] if scenario == "spot_flex" else 0
                demand = h.baseline + extra - reduced
                cover = ppa.block_mw if scenario == "ppa" else 0
                require(0 <= cover <= demand <= f.import_limit + EPS, f"Invalid physical volume at {h.utc}")
                spot = demand - cover
                spot_cost, ppa_cost = spot * h.price, cover * ppa.delivered_rate
                flex_cost = extra * f.marginal_cost_eur_mwh
                yield {
                    "scenario": scenario, "start_utc": h.utc.isoformat(), "start_local": h.local.isoformat(),
                    "market_date": date.isoformat(), "market_year": date.year, "market_month": date.replace(day=1).isoformat(),
                    "year_role": roles[date.year], "price_basis": h.basis, "price_eur_mwh": h.price,
                    "baseline_demand_mwh": h.baseline, "shift_in_mwh": extra, "shift_out_mwh": reduced,
                    "demand_mwh": demand, "ppa_mwh": cover, "spot_mwh": spot,
                    "spot_cost_eur": spot_cost, "ppa_cost_eur": ppa_cost,
                    "wholesale_cost_eur": spot_cost + ppa_cost, "flex_cost_eur": flex_cost,
                    "comparison_cost_eur": spot_cost + ppa_cost + flex_cost,
                }


def hand_check(zone, f):
    date = datetime(2024, 1, 8, tzinfo=zone).date()
    hours = []
    for hour, price in ((6, 40), (7, 50), (14, 120), (15, 90)):
        local = datetime(2024, 1, 8, hour, tzinfo=zone)
        hours.append(Hour(local.astimezone(UTC), local, price, "synthetic", 3.0))
    control_f = replace(f, donor_start_hour=14, donor_end_hour=22, receiver_start_hour=6, receiver_end_hour=14,
                        donor_max_mw=0.5, receiver_max_mw=0.5, import_limit=3.5,
                        marginal_cost_eur_mwh=5, shift_max_mwh_per_day=1)
    rows = list(dispatch([(date, hours)], {2024: "manual"}, Ppa(1, 85, 0), control_f, 20))
    expected = {"spot": (900, 0, 0), "ppa": (940, 0, 4), "spot_flex": (845, 1, 0)}
    for scenario, targets in expected.items():
        subset = [r for r in rows if r["scenario"] == scenario]
        totals = tuple(sum(r[name] for r in subset) for name in ("comparison_cost_eur", "shift_in_mwh", "ppa_mwh"))
        require(totals == targets and sum(r["demand_mwh"] for r in subset) == 12,
                f"Manual cost or demand check failed for {scenario}")
    no_shift = list(transfers(hours, control_f, 80))
    require(not no_shift and not list(transfers(hours, replace(control_f, import_limit=3), 0)),
            "Hurdle or import limit failed in the manual case")
    return rows


def sensitivity_cases(config, ppa, flex):
    yield "base_ppa", "ppa", "base", ppa.delivered_rate, ppa, flex
    yield "base_flex", "spot_flex", "base", flex.marginal_cost_eur_mwh, ppa, flex
    values = config["sensitivity"]
    for key, scenario, field in (
        ("ppa_strike_eur_mwh", "ppa", "strike_eur_mwh"),
        ("ppa_block_mw", "ppa", "block_mw"),
        ("flex_cost_eur_mwh", "spot_flex", "marginal_cost_eur_mwh"),
        ("flex_limit_mwh_day", "spot_flex", "shift_max_mwh_per_day"),
        ("flex_import_mw", "spot_flex", "import_limit"),
    ):
        for value in values[key]:
            if scenario == "ppa":
                yield f"{key}_{value:g}", scenario, key, value, replace(ppa, **{field: value}), flex
            else:
                yield f"{key}_{value:g}", scenario, key, value, ppa, replace(flex, **{field: value})


def sensitivity(days, roles, config, ppa, flex, hurdle):
    # The policy's calibrated hurdle is frozen across these alternatives.
    for case, scenario, parameter, value, case_ppa, case_flex in sensitivity_cases(config, ppa, flex):
        costs, spot_costs = Counter(), Counter()
        demand = hedged = shifted = peak = 0.0
        for row in dispatch(days, roles, case_ppa, case_flex, hurdle):
            date = row["market_date"]
            if row["scenario"] == "spot":
                spot_costs[date] += row["comparison_cost_eur"]
            if row["scenario"] == scenario:
                costs[date] += row["comparison_cost_eur"]
                demand += row["demand_mwh"]
                hedged += row["ppa_mwh"]
                shifted += row["shift_in_mwh"]
                peak = max(peak, row["demand_mwh"])
        yield {
            "case_id": case, "scenario": scenario, "parameter": parameter, "changed_value": value,
            "comparison_cost_eur": sum(costs.values()), "delta_to_spot_eur": sum(costs.values()) - sum(spot_costs.values()),
            "comparison_eur_mwh": sum(costs.values()) / demand,
            "p95_daily_comparison_eur": quantiles(costs.values(), n=20, method="inclusive")[18],
            "hedged_mwh_share": hedged / demand, "shifted_mwh": shifted, "peak_import_mw": peak,
        }


def export(db, out, table, filename, order):
    select = f"SELECT * FROM {table} ORDER BY {order}"
    db.execute(f"COPY ({select}) TO ? (FORMAT CSV, HEADER)", [str(out / f"{filename}.csv")])
    db.execute(f"COPY ({select}) TO ? (FORMAT PARQUET)", [str(out / f"{filename}.parquet")])


def verify(db, hours, days, ppa, flex, hurdle):
    size, keys, max_balance, max_cost, max_cost_components, max_peak = db.execute("""
        SELECT count(*), count(DISTINCT (scenario, start_utc)),
            max(abs(demand_mwh-spot_mwh-ppa_mwh)),
            max(abs(comparison_cost_eur-wholesale_cost_eur-flex_cost_eur)),
            max(abs(wholesale_cost_eur-ppa_cost_eur-spot_cost_eur)),
            max(demand_mwh)
        FROM fct_procurement_hour
    """).fetchone()
    require(size == keys == len(hours) * len(SCENARIOS), "Fact row coverage failed")
    require(max(max_balance, max_cost, max_cost_components) < EPS and max_peak <= flex.import_limit + EPS,
            "Fact energy, cost or power reconciliation failed")
    violations = db.execute("""
        SELECT count(*) FROM fct_procurement_hour WHERE spot_mwh < 0 OR ppa_mwh < 0 OR
            demand_mwh < 0 OR shift_in_mwh < 0 OR shift_out_mwh < 0
            OR abs(demand_mwh - (baseline_demand_mwh+shift_in_mwh-shift_out_mwh)) > 1e-8
            OR (shift_in_mwh>0 AND shift_out_mwh>0)
            OR abs(spot_cost_eur - spot_mwh*price_eur_mwh) > 1e-8
            OR abs(ppa_cost_eur - ppa_mwh*?) > 1e-8
            OR abs(flex_cost_eur - shift_in_mwh*?) > 1e-8
            OR (scenario='ppa' AND abs(ppa_mwh-?)>1e-8)
            OR (scenario<>'ppa' AND ppa_mwh<>0)
            OR (scenario<>'spot_flex' AND (shift_in_mwh<>0 OR shift_out_mwh<>0))
            OR (shift_in_mwh>0 AND (dayofweek(market_date) IN (0,6) OR
                 CAST(substr(start_local,12,2) AS INTEGER) NOT BETWEEN ? AND ? OR shift_in_mwh>?))
            OR (shift_out_mwh>0 AND (dayofweek(market_date) IN (0,6) OR
                 CAST(substr(start_local,12,2) AS INTEGER) NOT BETWEEN ? AND ? OR shift_out_mwh>?))
    """, [ppa.delivered_rate, flex.marginal_cost_eur_mwh, ppa.block_mw, flex.receiver_start_hour,
          flex.receiver_end_hour - 1, flex.receiver_max_mw, flex.donor_start_hour, flex.donor_end_hour - 1,
          flex.donor_max_mw]).fetchone()[0]
    require(violations == 0, f"{violations} hourly dispatch violations")
    balanced_days, max_day_diff, max_shift = db.execute("""
        SELECT count(*), max(energy_diff), max(shifted)
        FROM (
            SELECT market_date, max(demand_mwh)-min(demand_mwh) AS energy_diff, max(shifted_mwh) AS shifted
            FROM mart_procurement_day GROUP BY market_date HAVING count(*)=3 AND max(hours)=min(hours)
        )
    """).fetchone()
    require(balanced_days == len(days) and max_day_diff < EPS and max_shift <= flex.shift_max_mwh_per_day + EPS,
            "Daily energy parity or shift budget failed")
    require(db.execute("""
        SELECT count(*) = 0 FROM mart_procurement_day a
        JOIN mart_procurement_day b USING (market_date)
        WHERE a.scenario='spot' AND b.scenario='spot_flex' AND
              a.comparison_cost_eur + 1e-7 < b.comparison_cost_eur + b.shifted_mwh * ?
    """, [hurdle]).fetchone()[0], "Flexible schedules did not clear the net margin")
    stats = db.execute("""
        SELECT count(*), max(spread)
        FROM (
            SELECT start_utc, count(*) AS n, max(price_eur_mwh)-min(price_eur_mwh) AS spread
            FROM fct_procurement_hour GROUP BY start_utc HAVING n=3
        )
    """).fetchone()
    require(stats == (len(hours), 0), "Scenarios use different price series or hourly keys")
    return {
        "fact_rows": size, "distinct_hourly_keys": keys, "matched_market_hours": len(hours),
        "days_with_all_three_scenarios": balanced_days, "max_daily_demand_delta_mwh": max_day_diff,
        "max_hourly_supply_residual_mwh": max_balance, "max_hourly_cost_residual_eur": max(max_cost, max_cost_components),
        "max_import_mw": max_peak, "max_shift_mwh_day": max_shift, "manual_control": "passed",
        "bankability_price_comparison": "exact",
    }


def build(args):
    config = json.loads(args.assumptions.read_text(encoding="utf-8"))
    periods, roles, years = scenario_window(config, getattr(args, "through_year", DEFAULT_END_YEAR))
    p, plant = config["ppa"], config["plant"]
    ppa = Ppa(p["block_mw"], p["strike_eur_mwh"], p["fee_eur_mwh"])
    flex = Flex(**config["flexibility"], import_limit=plant["site_import_limit_mw"])
    require(0 < ppa.block_mw <= plant["base_mw"], "The physical block must fit the constant base load")
    require(0 <= plant["weekday_start_hour"] < plant["weekday_end_hour"] <= 24
            and 0 <= flex.receiver_start_hour < flex.receiver_end_hour <= flex.donor_start_hour < flex.donor_end_hour <= 24,
            "Invalid local production or flexibility windows")
    require(min(flex.donor_max_mw, flex.receiver_max_mw, flex.shift_max_mwh_per_day) > 0
            and flex.marginal_cost_eur_mwh >= 0 and ppa.fee_eur_mwh >= 0
            and flex.import_limit >= plant["base_mw"] + plant["weekday_extra_mw"],
            "Invalid scenario costs or plant power limits")
    require(plant["public_holidays_modeled"] is False, "This plant profile uses weekdays without holiday overrides")

    zone = ZoneInfo(config["time_zone"])
    hours = read_prices(args.market_db, zone, plant, years)
    check_bankability(args.bankability_db, hours)
    days = calendar_days(hours)
    dst = Counter(len(items) for _, items in days)
    require(dst == day_durations(years), "Unexpected local day durations")
    calibration = calibrate([(d, h) for d, h in days if roles[d.year] == "calibration"], flex)
    hurdle = calibration["minimum_net_spread_eur_mwh"]
    evaluation = [(d, h) for d, h in days if roles[d.year] == "evaluation"]

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not list(out.iterdir()), "Use a new empty output directory")
    bridge = out / "procurement_bridge.csv"
    rows_out(bridge, dispatch(days, roles, ppa, flex, hurdle))
    rows_out(out / "manual_control.csv", hand_check(zone, flex))
    rows_out(out / "sensitivity_2024_2025.csv", sensitivity(evaluation, roles, config, ppa, flex, hurdle))

    with duckdb.connect(str(out / "procurement.duckdb")) as db:
        db.execute("SET TimeZone='UTC'")
        db.execute("""CREATE TABLE fct_procurement_hour AS
            SELECT * FROM read_csv(?, header=true, types={'start_utc':'TIMESTAMPTZ','start_local':'VARCHAR'})""",
                   [str(bridge)])
        db.execute(Path(__file__).with_name("procurement_tables.sql").read_text(encoding="utf-8"))
        db.execute("CREATE TABLE mart_procurement_sensitivity AS SELECT * FROM read_csv(?)",
                   [str(out / "sensitivity_2024_2025.csv")])
        stats = verify(db, hours, days, ppa, flex, hurdle)
        require(db.execute("""SELECT count(*)=2 AND max(abs(a.comparison_cost_eur-b.comparison_cost_eur)) < 1e-6
              AND max(abs(a.p95_daily_comparison_eur-b.p95_daily_comparison_eur)) < 1e-6
              FROM mart_procurement_summary a JOIN mart_procurement_sensitivity b USING (scenario)
              WHERE a.period_role='evaluation_combined' AND b.parameter='base'""").fetchone()[0],
                "Independent sensitivity base does not match the SQL summary")
        for table, filename, order in (
            ("mart_procurement_summary", "period_comparison", "period_id, scenario"),
            ("mart_procurement_month", "monthly_comparison", "market_month, scenario"),
            ("mart_procurement_day", "daily_comparison", "market_date, scenario"),
            ("mart_procurement_ppa_threshold", "ppa_break_even", "period_id"),
            ("mart_procurement_expensive_day", "expensive_day_examples", "spot_cost_rank"),
            ("mart_procurement_sensitivity", "sensitivity_2024_2025", "case_id"),
        ):
            export(db, out, table, filename, order)
        db.execute("COPY (SELECT * FROM fct_procurement_hour ORDER BY scenario,start_utc) TO ? (FORMAT PARQUET)",
                   [str(out / "hourly_procurement.parquet")])
        print(db.execute("""SELECT period_id, scenario, round(comparison_eur_mwh,2) AS eur_mwh,
           round(p95_daily_comparison_eur,2) AS daily_p95_eur, round(delta_to_spot_eur,2) AS delta_eur
           FROM mart_procurement_summary ORDER BY period_id, scenario""").fetchall())
        db.execute("CHECKPOINT")

    bridge.unlink()
    stats.update({"hours_by_year": years, "price_basis_rows": dict(Counter(h.basis for h in hours)),
                  "local_days_by_duration": dict(dst), "calibration": calibration})
    json_out(out / "quality.json", stats)
    json_out(out / "assumptions.json", {**config, "periods": periods, "derived": {"ppa_delivered_eur_mwh": ppa.delivered_rate,
                                                            "calibration": calibration}})
    json_out(out / "source_manifest.json", {
        "release": f"procurement-{config['version']}-{config['vintage']}",
        "market_database_sha256": sha(args.market_db), "scenario_years": years,
        "bankability_database_sha256": sha(args.bankability_db),
        "market_source": "Bundesnetzagentur | SMARD.de · market.mart_market_hour · DE–LU day-ahead",
        "input_config_sha256": sha(args.assumptions),
        "output_hashes": {path.name: sha(path) for path in sorted(out.iterdir()) if path.is_file()},
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("market-db", "bankability-db", "assumptions", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--through-year", type=int, choices=(DEFAULT_END_YEAR, YEAR_CLOSE), default=DEFAULT_END_YEAR)
    build(parser.parse_args())
