"""Replay the released historic inputs under matched export limits."""
from collections import Counter
from dataclasses import replace
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
import sys

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scenarios.bankability_dispatch import Interval, Settings, calibrate, require, simulate
from scenarios.year_window import hours_in_year, start_of_year


YEAR = 2025
DEMO_FILE = "decision_lab_2025.csv"
CAPACITIES = (1, 2, 3, 4, 5, 6, 8)
EXPORT_LIMITS = (1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5)
FILES = ("source_manifest.json", "assumptions.json", "scenario_intervals.parquet", "annual_comparison.csv")


def read_inputs(directory, year, require_synthetic):
    manifest = json.loads((directory / FILES[0]).read_text(encoding="utf-8-sig"))
    if require_synthetic:
        require(manifest.get("data_status") == "synthetic", "Expected a synthetic fixture")
    require(manifest["market_zone"] == "DE-LU" and manifest["resolution_minutes"] == 60,
            "Expected the released hourly DE–LU scenario inputs")
    for name in FILES[1:]:
        with (directory / name).open("rb") as file:
            require(hashlib.file_digest(file, "sha256").hexdigest() == manifest["output_hashes"][name],
                    f"Bankability input digest differs for {name}")
    settings = Settings.from_inputs(json.loads((directory / FILES[1]).read_text(encoding="utf-8-sig")))
    # The interval fact stores scaled inputs. The released calibration and evaluation
    # are in raw units only when both baseline scale factors are 1.
    require(settings.price_scale == settings.projection_scale == 1, "Expected unscaled historical inputs")
    import duckdb

    try:
        with duckdb.connect() as db:
            db.execute("SET TimeZone = 'UTC'")
            records = db.execute("""
                SELECT CAST(start_utc AS TIMESTAMPTZ), price_eur_mwh, price_basis,
                       pv_potential_mwh, pv_model_source, CAST(pv_source_time_utc AS TIMESTAMPTZ)
                FROM read_parquet(?)
                WHERE scenario = 'pv_only' AND market_year IN (?, ?)
                ORDER BY CAST(start_utc AS TIMESTAMPTZ)
            """, [str(directory / FILES[2]), settings.calibration_year, year]).fetchall()
    except duckdb.Error as error:
        raise ValueError(f"Unable to read bankability interval data: {error}") from error
    intervals = {}
    for stamp, price, price_basis, pv, pv_source, pv_time in records:
        interval = Interval(stamp, price, price_basis, pv, pv_source, pv_time)
        require(math.isfinite(price) and math.isfinite(pv) and pv >= 0, "Invalid price or PV input")
        intervals.setdefault(interval.local.year, []).append(interval)
    for selected_year in (settings.calibration_year, year):
        rows = intervals.get(selected_year, [])
        start = start_of_year(selected_year)
        require(len(rows) == hours_in_year(selected_year)
                and all(row.start == start + timedelta(hours=index) for index, row in enumerate(rows)),
                f"Input coverage for {selected_year} is incomplete or duplicated")
    hurdle, _ = calibrate(intervals[settings.calibration_year], settings)
    return settings, intervals[year], hurdle


def operating_cash(intervals, settings, hurdle, battery):
    return math.fsum(
        row["pv_revenue_eur"] + row["battery_revenue_eur"] - row["battery_wear_eur"]
        for row in simulate(intervals, settings, hurdle, battery)
    ) - (settings.battery_opex_year if battery else 0)


@st.cache_data(show_spinner=False)
def evaluate(directory, year, input_versions, *, require_synthetic=False):
    settings, intervals, hurdle = read_inputs(directory, year, require_synthetic)
    require(settings.capacity_mwh in CAPACITIES and settings.export_mw in EXPORT_LIMITS,
            "The reference configuration is outside the evaluation grid")
    rows = []
    for limit in EXPORT_LIMITS:
        case = replace(settings, export_mw=limit)
        pv_only = operating_cash(intervals, case, hurdle, battery=False)
        for capacity in CAPACITIES:
            case = replace(case, capacity_mwh=capacity)
            uplift = operating_cash(intervals, case, hurdle, battery=True) - pv_only
            capex = max(0.0, uplift / case.recovery_factor)
            rows.append({
                "capacity_mwh": capacity,
                "export_limit_mw": limit,
                "operating_uplift_eur": uplift,
                "break_even_capex_eur": capex,
                "break_even_eur_per_kwh": capex / (capacity * 1000),
                "reference_cost_eur": case.upfront_battery_eur,
                "effective_soc_limit_mwh": case.daily_soc_limit,
            })
    result = pd.DataFrame(rows)
    baseline = result.loc[(result.capacity_mwh == settings.capacity_mwh)
                          & (result.export_limit_mw == settings.export_mw)].iloc[0]
    comparison = pd.read_csv(directory / FILES[3]).set_index("market_year").loc[year]
    require(math.isclose(baseline.operating_uplift_eur, comparison.delta_operating_eur, abs_tol=0.01),
            "The reference result does not match the existing bankability report")
    return result, settings, Counter(row.pv_source for row in intervals), Counter(row.price_basis for row in intervals)


def render_battery_decision_lab(release, metadata, show_chart):
    synthetic = metadata.get("data_status") == "synthetic"
    st.header("Battery Decision Lab")
    year = YEAR
    directory = release.path("bankability", "")
    if synthetic:
        st.info("Synthetic 2025 demonstration · Simulated hourly prices and PV generation.")
    else:
        from annual_comparison import select_annual
        annual, errors = select_annual(release.root, data_status="historical")
        if annual and annual[1].get("release_scope") == "full":
            year = st.selectbox("Delivery year", [2025, 2026], index=1)
            if year == 2026:
                directory = annual[0] / "bankability" / annual[1]["release"]
        elif errors:
            st.warning("Annual release unavailable. Showing 2025.")
        st.caption(f"{year} historical replay · SMARD DE–LU hourly prices · modelled 5 MWp solar plant near Straubing")
    try:
        if synthetic and (directory / DEMO_FILE).is_file():
            rows = pd.read_csv(directory / DEMO_FILE)
            settings = Settings.from_inputs(release.read("bankability", "assumptions.json"))
        else:
            # File stats invalidate the Streamlit cache if a local release is replaced.
            versions = tuple((stat.st_size, stat.st_mtime_ns) for stat in
                             ((directory / name).stat() for name in FILES))
            with st.spinner("Replaying hourly battery configurations…"):
                rows, settings, pv_sources, price_basis = evaluate(
                    directory, year, versions, require_synthetic=synthetic)
    except (OSError, KeyError, ValueError) as error:
        st.error(f"The battery scenario grid is unavailable. {error}")
        return

    left, right = st.columns(2)
    capacity = left.selectbox("Usable battery capacity (MWh)", CAPACITIES,
                              index=CAPACITIES.index(settings.capacity_mwh), key="decision_lab_capacity")
    limit = right.selectbox("Shared grid export limit (MW)", EXPORT_LIMITS,
                            index=EXPORT_LIMITS.index(settings.export_mw), key="decision_lab_export")
    selected = rows.loc[(rows.capacity_mwh == capacity) & (rows.export_limit_mw == limit)].iloc[0]
    tiles = st.columns(4)
    for tile, (name, value) in zip(tiles, (
        ("Break-even incremental CAPEX", f"€{selected.break_even_capex_eur:,.0f}"),
        ("Break-even per usable kWh", f"€{selected.break_even_eur_per_kwh:,.0f}/kWh"),
        ("Operating uplift", f"€{selected.operating_uplift_eur:,.0f}/year"),
        (f"Cost at €{settings.battery_capex_per_kwh:g}/usable kWh", f"€{selected.reference_cost_eur:,.0f}"),
    ), strict=True):
        tile.metric(name, value, border=True)
    if selected.operating_uplift_eur <= 0:
        st.info("This case does not cover incremental operating costs. It supports €0 of additional CAPEX.")
    st.caption(f"Effective daily SOC limit for this configuration: {selected.effective_soc_limit_mwh:.2f} MWh. "
               "The policy reserves sufficient export headroom to empty the battery by day end.")

    view = rows.assign(capex_thousand=rows.break_even_capex_eur / 1000)
    grid = alt.Chart(view).encode(
        x=alt.X("capacity_mwh:O", title="Usable battery capacity (MWh)", sort=list(CAPACITIES)),
        y=alt.Y("export_limit_mw:O", title="Shared grid export limit (MW)", sort=list(reversed(EXPORT_LIMITS))),
    )
    cells = grid.mark_rect().encode(
        color=alt.Color("capex_thousand:Q", title="Break-even CAPEX (€k)", scale=alt.Scale(scheme="teals")),
        tooltip=[
            alt.Tooltip("capacity_mwh:Q", title="Usable MWh"),
            alt.Tooltip("export_limit_mw:Q", title="Export MW"),
            alt.Tooltip("break_even_capex_eur:Q", title="Break-even CAPEX (€)", format=",.0f"),
            alt.Tooltip("break_even_eur_per_kwh:Q", title="Break-even €/kWh", format=",.0f"),
            alt.Tooltip("operating_uplift_eur:Q", title="Operating uplift (€/year)", format=",.0f"),
        ],
    )
    labels = grid.mark_text(fontSize=12).encode(
        text=alt.Text("capex_thousand:Q", format=".0f"),
        color=alt.condition(alt.datum.capex_thousand > view.capex_thousand.max() * 0.62,
                            alt.value("white"), alt.value("#17362F")),
    )
    active = grid.transform_filter((alt.datum.capacity_mwh == capacity) & (alt.datum.export_limit_mw == limit))
    show_chart(cells + labels + active.mark_rect(fillOpacity=0, stroke="#142E49", strokeWidth=3), height=340)

    with st.expander("Assumptions and data coverage"):
        st.write(
            f"Each cell compares PV plus storage with PV alone at the same export limit. "
            f"The battery charges from PV only, holds charge and discharge power at {settings.charge_mw:g} MW "
            f"and {settings.discharge_mw:g} MW, and has {settings.efficiency:.0%} round-trip efficiency. "
            f"Fixed battery OPEX is €{settings.battery_opex_year:,.0f}/year and wear costs "
            f"€{settings.wear_per_mwh:g}/MWh discharged. The dispatch rule was calibrated on "
            f"{settings.calibration_year} and stays fixed across configurations."
        )
        st.write(
            f"The threshold is positive operating uplift divided by the capital recovery factor "
            f"({settings.return_rate:.0%}, {settings.life_years} years). It is the total incremental upfront budget "
            "for storage and any connection costs. This replays one year as an annual cash-flow assumption. "
            "The analysis covers day-ahead dispatch and uses a modelled PV profile."
        )
        if synthetic:
            st.write(
                "The 8,760 hourly prices and PV values are deterministic fixtures. "
                "The 2023 calibration inputs are synthetic as well. "
                "The historical 2025 findings are documented in the GitHub README."
            )
        else:
            st.write(
                f"{sum(price_basis.values()):,} delivery hours in Europe/Berlin, including "
                f"{price_basis['mean_of_4_quarters']:,} hourly means of four native quarter-hour prices. "
                f"PVGIS SARAH-3 supplies modelled generation, with {pv_sources['ERA5_fill']} hourly ERA5 fills. "
                f"Bankability release: {release.version}."
            )
    st.download_button("Download scenario grid (CSV)", rows.to_csv(index=False),
                       file_name=f"battery_decision_lab_{year}_{'synthetic' if synthetic else 'historical'}.csv",
                       mime="text/csv")
