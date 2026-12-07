"""Chronological, PV-only battery dispatch for a merchant project screening."""

from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
import math
from statistics import quantiles
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
EPS = 1e-8


def require(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class Interval:
    start: datetime
    price: float
    price_basis: str
    pv_mwh: float
    pv_source: str
    pv_source_time: datetime

    @property
    def local(self):
        return self.start.astimezone(BERLIN)


@dataclass(frozen=True)
class Settings:
    pv_mwp: float
    inverter_mw: float
    charge_mw: float
    discharge_mw: float
    capacity_mwh: float
    efficiency: float
    export_mw: float
    curtailment: float
    projection_scale: float
    price_scale: float
    pv_floor_eur_per_mwh: float
    charge_from: int
    charge_until: int
    early_export_from: int
    terminal_hours: tuple[int, ...]
    calibration_year: int
    spread_quantile: float
    pv_capex_per_kwp: float
    pv_opex_per_kwp: float
    battery_capex_per_kwh: float
    battery_opex_year: float
    wear_per_mwh: float
    incremental_grid_capex: float
    return_rate: float
    life_years: int

    @classmethod
    def from_inputs(cls, config):
        p, b, g, r, e = (config[k] for k in ("pv", "battery", "grid", "rule", "economics"))
        require(b["grid_charge_enabled"] is False and g["import_limit_mw"] == 0,
                "This model accepts PV-only charging and a zero import limit")
        require(r["starting_soc_mwh"] == r["terminal_soc_mwh"] == 0,
                "The daily zero-SOC policy requires matching zero terminal conditions")
        return cls(p["nominal_mwp"], p["inverter_mw_ac"], b["charge_mw_ac"], b["discharge_mw_ac"],
                   b["usable_soc_mwh"], b["round_trip_efficiency"], g["export_limit_mw"],
                   g["uniform_pv_curtailment_fraction"], e["pv_scale"], e["spot_price_scale"],
                   r["pv_export_price_floor_eur_per_mwh"], r["charge_from_local_hour"],
                   r["charge_until_local_hour"], r["early_export_from_local_hour"], tuple(r["terminal_local_hours"]),
                   r["calibration_year"], r["spread_quantile"], p["capex_eur_per_kwp"],
                   p["fixed_opex_eur_per_kwp_year"], b["capex_eur_per_usable_kwh"], b["fixed_opex_eur_year"],
                   b["wear_eur_per_discharged_mwh"], g["incremental_connection_capex_eur"],
                   e["capital_recovery_rate"], e["battery_life_years"])

    @property
    def eta(self):
        return math.sqrt(self.efficiency)

    @property
    def terminal_output_per_hour(self):
        return min(self.discharge_mw, self.export_mw)

    @property
    def daily_soc_limit(self):
        return min(self.capacity_mwh, len(self.terminal_hours) * self.terminal_output_per_hour / self.eta)

    @property
    def upfront_battery_eur(self):
        return self.capacity_mwh * 1000 * self.battery_capex_per_kwh + self.incremental_grid_capex

    @property
    def recovery_factor(self):
        return self.return_rate / (1 - (1 + self.return_rate) ** -self.life_years) if self.return_rate else 1 / self.life_years


def days(intervals):
    for market_day, rows in groupby(intervals, key=lambda x: x.local.date()):
        yield market_day, list(rows)


def calibrate(intervals, s):
    positive_spreads = []
    sample_days = 0
    for date, daily in days(intervals):
        if date.year != s.calibration_year:
            continue
        sample_days += 1
        charge_prices = [max(0.0, x.price) for x in daily if s.charge_from <= x.local.hour < s.charge_until]
        night_prices = [x.price for x in daily if x.local.hour in s.terminal_hours]
        require(len(night_prices) == len(s.terminal_hours) and charge_prices, f"Calibration window missing on {date}")
        margin = s.efficiency * (min(night_prices) - s.wear_per_mwh) - min(charge_prices)
        if margin > 0:
            positive_spreads.append(margin)
    require(sample_days == 365 and len(positive_spreads) > 1, "Calibration input did not cover 2023")
    percent = round(s.spread_quantile * 100)
    require(0 < percent < 100 and percent / 100 == s.spread_quantile, "Spread quantile must be a whole percentile")
    spread = quantiles(positive_spreads, n=100, method="inclusive")[percent - 1]
    return spread, {"year": s.calibration_year, "days": sample_days, "positive_spread_days": len(positive_spreads)}


def dispatch_day(daily, s, hurdle, battery):
    """Use only the day's published price ladder and the PV metered for the current hour."""
    terminal = [x for x in daily if x.local.hour in s.terminal_hours]
    require(len(terminal) == len(s.terminal_hours), "Day has missing or repeated terminal slots")
    require(all(x.pv_mwh * s.projection_scale <= EPS for x in terminal), "Terminal export window has PV output")
    terminal_floor = min(x.price * s.price_scale for x in terminal)
    net_sale_input = s.efficiency * (terminal_floor - s.wear_per_mwh)
    eligible = [x for x in daily if x.local.hour >= s.early_export_from and x.price * s.price_scale >= terminal_floor]
    slots = math.ceil(s.daily_soc_limit * s.eta / s.terminal_output_per_hour - EPS)
    peak_hours = {x.start for x in sorted(eligible, key=lambda x: (-x.price, x.start))[:slots]}
    soc = 0.0
    for i, x in enumerate(daily):
        local = x.local
        price = x.price * s.price_scale
        raw = x.pv_mwh * s.projection_scale
        ac = min(raw, s.inverter_mw)
        clipped = raw - ac
        network_cut = ac * s.curtailment
        available = ac - network_cut
        positive = price > s.pv_floor_eur_per_mwh
        sellable = min(available, s.export_mw) if positive else 0.0
        charge = discharge = 0.0
        soc_before = soc
        if battery and s.charge_from <= local.hour < s.charge_until and net_sale_input >= hurdle:
            eligible_pv = available if net_sale_input - price >= hurdle else available - sellable
            charge = min(eligible_pv, s.charge_mw, max(0.0, s.daily_soc_limit - soc) / s.eta)
        remaining = available - charge
        direct = min(remaining, s.export_mw) if positive else 0.0
        if battery and soc > EPS and local.hour >= s.early_export_from:
            max_out = min(soc * s.eta, s.discharge_mw, s.export_mw - direct)
            if x.start in peak_hours:
                discharge = max_out
            elif local.hour in s.terminal_hours:
                remaining_terminal = sum(z.start > x.start for z in terminal)
                must_discharge = max(0.0, soc * s.eta - remaining_terminal * s.terminal_output_per_hour)
                discharge = min(max_out, must_discharge)
        soc = soc_before + charge * s.eta - discharge / s.eta
        if abs(soc) < EPS:
            soc = 0.0
        after_price_cut = remaining if positive else 0.0
        economic_cut = remaining - after_price_cut
        grid_spill = after_price_cut - direct
        loss = charge * (1 - s.eta) + discharge * (1 / s.eta - 1)
        wear = discharge * s.wear_per_mwh
        require(-EPS <= soc <= s.capacity_mwh + EPS and charge * discharge < EPS, "Invalid SOC or simultaneous dispatch")
        require(charge <= s.charge_mw + EPS and discharge <= s.discharge_mw + EPS, "Battery power exceeded")
        require(direct + discharge <= s.export_mw + EPS, "Export limit exceeded")
        require(abs(raw - (clipped + network_cut + direct + charge + economic_cut + grid_spill)) < EPS,
                "PV energy not conserved")
        require(abs(charge - discharge - (soc - soc_before) - loss) < EPS, "Battery energy not conserved")
        # Measure actual displaced PV sales after the export constraint. This can
        # differ from the economic eligibility bucket when grid headroom remains.
        pv_sales_displaced = sellable - direct
        yield {
            "scenario": "pv_battery" if battery else "pv_only", "start_utc": x.start.isoformat(),
            "start_local": local.isoformat(), "market_date": local.date().isoformat(),
            "market_year": local.year, "market_month": local.replace(day=1).date().isoformat(),
            "price_eur_mwh": price, "price_basis": x.price_basis, "pv_model_source": x.pv_source,
            "pv_source_time_utc": x.pv_source_time.isoformat(), "pv_potential_mwh": raw,
            "inverter_clipping_mwh": clipped, "assumed_network_curtailment_mwh": network_cut,
            "pv_direct_export_mwh": direct, "pv_battery_charge_mwh": charge,
            "pv_charge_without_displacing_sales_mwh": charge - pv_sales_displaced,
            "pv_charge_displacing_sales_mwh": pv_sales_displaced, "battery_grid_import_mwh": 0.0,
            "battery_discharge_mwh": discharge, "battery_losses_mwh": loss,
            "connection_spill_mwh": grid_spill, "voluntary_price_curtailment_mwh": economic_cut,
            "total_export_mwh": direct + discharge, "soc_start_mwh": soc_before, "soc_end_mwh": soc,
            "pv_revenue_eur": direct * price, "battery_revenue_eur": discharge * price,
            "grid_charge_cost_eur": 0.0, "battery_wear_eur": wear,
            "battery_discharge_equivalent_cycles": discharge / (s.capacity_mwh * s.eta) if battery else 0.0,
        }
    require(abs(soc) <= EPS, "Day closed with nonzero SOC")


def simulate(intervals, s, hurdle, battery):
    for _, daily in days(intervals):
        yield from dispatch_day(daily, s, hurdle, battery)


def manual_control(s):
    """Five hand-calculated slots with negative price, export cap and held-back PV."""
    from dataclasses import replace
    from datetime import UTC

    case = replace(s, efficiency=0.81, export_mw=3, charge_mw=2, discharge_mw=2, capacity_mwh=4)
    def interval(hour, price, gen):
        stamp = datetime(2025, 6, 2, hour, tzinfo=BERLIN).astimezone(UTC)
        return Interval(stamp, price, "manual_fixture", gen, "fixture", stamp)
    daily = [interval(8, -20, 3), interval(12, 20, 4.2), interval(18, 120, 2.5), interval(22, 100, 0), interval(23, 80, 0)]
    with_battery, pv_alone = (list(dispatch_day(daily, case, 0, flag)) for flag in (True, False))
    expected = [
        (2, 0, 0, 1.8), (2, 0, 2.2, 3.6), (0, 0.5, 2.5, 3.6 - 0.5 / 0.9),
        (0, 2, 0, 3.6 - 2.5 / 0.9), (0, 0.74, 0, 0),
    ]
    columns = ("pv_battery_charge_mwh", "battery_discharge_mwh", "pv_direct_export_mwh", "soc_end_mwh")
    for row, target in zip(with_battery, expected, strict=True):
        require(all(abs(row[k]-v) < EPS for k,v in zip(columns, target)), "Hand-calculated slot failed")
    gross_pv, gross_hybrid = (sum(r["pv_revenue_eur"]+r["battery_revenue_eur"] for r in results)
                              for results in (pv_alone, with_battery))
    wear = sum(r["battery_wear_eur"] for r in with_battery)
    require(abs(gross_pv-360) < EPS and abs(gross_hybrid-663.2) < EPS and abs(gross_hybrid-gross_pv-wear-287) < EPS,
            "Hand-calculated financial waterfall failed")
    require(abs(sum(r["battery_losses_mwh"] for r in with_battery)-0.76) < EPS, "Manual loss control failed")
    return with_battery + pv_alone
