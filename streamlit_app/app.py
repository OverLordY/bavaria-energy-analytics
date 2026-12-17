"""Local Streamlit presentation of the Bavaria shared analytics release."""

from pathlib import Path

import streamlit as st

from data import (
    bankability_metrics, current_release, district_metrics, market_metrics,
    procurement_metrics,
)

MUTED, GREEN, AMBER, BLUE = "#667C75", "#0B8570", "#BF6228", "#3B80B3"
STRATEGIES = {"spot": "Spot", "ppa": "PPA + spot", "spot_flex": "Spot + flexibility"}
DISTRICT_FIELDS = {
    "PV capacity": ("pv_gross_mwp", "PV gross · MWp", "oranges"),
    "Battery energy": ("battery_usable_mwh", "Battery usable · MWh", "teals"),
    "Battery power": ("battery_net_mw", "Battery net · MW", "blues"),
}

st.set_page_config(page_title="Bavaria Energy Analytics", page_icon="☀", layout="wide")
st.markdown("""
<style>
.block-container { max-width: 1330px; padding-top: 2rem; }
.st-key-project_findings { max-width: 940px; }
.hero {
  background: linear-gradient(112deg, #123a32 0%, #145347 65%, #1a6855 100%);
  border-radius: 24px; padding: 2.45rem 2.65rem; margin-bottom: 1.15rem; color: #e6f4ee;
}
.hero h1 { margin: 0; padding: 0; color: #fff; font-size: clamp(2.15rem, 3.6vw, 3.45rem); letter-spacing: -.06em; line-height: 1.13; }
.hero p { margin: .64rem 0 0; font-size: 1.03rem; color: #e2efe9; }
[data-testid="stMetricLabel"] p { font-weight: 600; }
[data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; }
[data-testid="stMetricValue"] > div { font-size: clamp(1.05rem, 2.1vw, 1.75rem); }
.stVegaLiteChart svg text { fill: currentColor; }
@media (max-width: 990px) {
  div[data-testid="stHorizontalBlock"]:has([data-testid="stVegaLiteChart"]) { flex-direction: column; }
  div[data-testid="stHorizontalBlock"]:has([data-testid="stVegaLiteChart"]) > div[data-testid="stColumn"] {
    flex: none; width: 100%; min-width: 100%;
  }
}
@media (max-width: 650px) {
  .block-container { padding: .95rem 1rem; }
  .hero { border-radius: 15px; padding: 1.5rem; }
}
</style>
<div class="hero"><h1>Bavaria Energy Analytics</h1>
<p>Day-ahead prices, solar and battery capacity, and electricity procurement.</p>
<p style="font-size:0.94rem">Research and analytics by <a style="color:#fff;font-weight:700;text-decoration:underline" href="https://github.com/OverLordY" target="_blank" rel="noopener noreferrer">Yuriy Yurchak</a> · Analytics Engineer · <a style="color:#fff;text-decoration:underline" href="https://github.com/OverLordY/bavaria-energy-analytics" target="_blank" rel="noopener noreferrer">Original project on GitHub</a> · <a style="color:#fff;text-decoration:underline" href="https://doi.org/10.5281/zenodo.25303122" target="_blank" rel="noopener noreferrer">Zenodo DOI</a></p></div>
""", unsafe_allow_html=True)


@st.cache_data(show_spinner=False)
def load(release, module, name):
    return release.read(module, name)


def number(value, suffix=""):
    import pandas as pd
    return "—" if value is None or pd.isna(value) else f"{value:,.2f}{suffix}"


def currency(value, signed=False):
    import pandas as pd
    return "—" if value is None or pd.isna(value) else f"{'+' if signed and value > 0 else ''}{'−' if value < 0 else ''}€{abs(value):,.2f}"


def metrics(values):
    for column, (label, value) in zip(st.columns(len(values)), values):
        column.metric(label, value, border=True)


def show_chart(chart, height=300):
    st.altair_chart(
        chart.properties(height=height).configure_view(stroke=None).configure_axis(
            labelFontSize=12, titleFontSize=12, labelLimit=190
        ).configure_legend(labelFontSize=12, titleFontSize=12, orient="bottom"),
        width="stretch",
    )


def show_table(rows, fields, *, column_order=None):
    import pandas as pd
    view = rows[list(fields)].rename(columns=fields).round(2)
    formats = {
        label: st.column_config.NumberColumn(format="%d" if pd.api.types.is_integer_dtype(view[label]) else "localized")
        for label in view if pd.api.types.is_numeric_dtype(view[label])
    }
    st.dataframe(view, hide_index=True, column_config=formats, column_order=column_order, width="stretch")


def market_page(release, metadata):
    import pandas as pd
    import altair as alt
    st.header("Electricity market")
    hour = load(release, "bi", "market_hourly.csv")
    native = load(release, "bi", "market_native_15m.csv")
    months = hour.market_month.str.slice(0, 7).tolist()
    left, right = st.columns(2)
    first, last = left.select_slider("Market months", options=months, value=(months[0], months[-1]), key="market_range")
    resolution = right.radio("Settlement view", ["Hourly", "Native 15-minute"], horizontal=True)
    data = hour if resolution == "Hourly" else native
    selected = data[data.market_month.str.slice(0, 7).between(first, last)].copy()
    if resolution == "Native 15-minute":
        st.caption("Native 15-minute data start in October 2025. Choose Hourly to view earlier months.")
    if selected.empty:
        st.warning("No native 15-minute data in the selected months. Choose dates from October 2025 onward.")
        return

    result = market_metrics(selected)
    negative_share = result["negative_share"]
    coverage = result["priced_hours"] / result["expected_hours"] if result["expected_hours"] else None
    metrics([
        ("Negative-price time", number(result["negative_hours"], " h")),
        ("Negative share", number(None if negative_share is None else negative_share * 100, "%")),
        ("Time-weighted price", currency(result["average_price"]) + "/MWh"),
        ("PV capture price", currency(result["capture_price"]) + "/MWh"),
    ])
    st.caption(f"{result['priced_hours']:,.2f} of {result['expected_hours']:,.2f} expected hours priced "
               f"({number(None if coverage is None else coverage * 100, '%')}). "
               f"Displayed months {selected.market_month.iloc[0][:7]} to {selected.market_month.iloc[-1][:7]}. "
               f"The market release ends in {months[-1]}.")
    if coverage is not None and coverage < 1:
        st.warning("Some hours have no price. Missing prices are excluded from the price-based metrics.")
    selected["Day-ahead"] = (selected.price_time_integral / selected.priced_hours).where(selected.priced_hours != 0)
    selected["PV capture"] = (selected.pv_revenue_proxy_eur / selected.priced_pv_mwh).where(selected.priced_pv_mwh != 0)
    selected["Month"] = pd.to_datetime(selected.market_month)
    price, negative = st.columns([1.5, 1])
    with price:
        st.subheader("Day-ahead and PV capture prices")
        long = selected.melt(id_vars="Month", value_vars=["Day-ahead", "PV capture"], var_name="Series", value_name="Price")
        chart = alt.Chart(long).mark_line(point=True, strokeWidth=2.5).encode(
            x=alt.X("Month:T", title=None), y=alt.Y("Price:Q", title="€/MWh", scale=alt.Scale(zero=False)),
            color=alt.Color("Series:N", scale=alt.Scale(domain=["Day-ahead", "PV capture"], range=[BLUE, AMBER])),
            tooltip=[alt.Tooltip("Month:T", format="%b %Y"), "Series:N", alt.Tooltip("Price:Q", format=",.2f")],
        )
        show_chart(chart)
    with negative:
        st.subheader("Hours with negative prices")
        show_chart(alt.Chart(selected).mark_bar(color=GREEN, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
            x=alt.X("Month:T", title=None),
            y=alt.Y("negative_hours:Q", title="Hours"),
            tooltip=[alt.Tooltip("Month:T", format="%b %Y"), alt.Tooltip("negative_hours:Q", title="Hours", format=",.2f")],
        ))
    with st.expander("Market data and definitions"):
        generation = "simulated German" if metadata.get("data_status") == "synthetic" else "actual German"
        st.write(f"The price series represents the Germany–Luxembourg bidding zone. PV capture uses {generation} "
                 "PV generation as weights. Negative share uses only priced hours. The hourly and native series "
                 "overlap from October 2025.")
        st.markdown("[Market data source and methodology | SMARD](https://www.smard.de/)")
        show_table(selected, {"market_month": "Month", "negative_hours": "Negative hours",
                              "priced_hours": "Priced hours", "expected_hours": "Expected hours",
                              "Day-ahead": "Day-ahead €/MWh", "PV capture": "PV capture €/MWh"})


def clockwise_ring(ring, clockwise):
    signed_area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:]))
    return ring if (signed_area < 0) == clockwise else ring[::-1]


@st.cache_resource(show_spinner=False, max_entries=3)
def map_features(release, geometry_version):
    # Shared read-only geometry. Filter-specific properties are built in fresh dictionaries.
    # Vega's spherical projection requires clockwise exterior rings in this hemisphere.
    features = release.read("bi", "bavaria_kreise.geojson")["features"]
    rendered = []
    for feature in features:
        geometry = feature["geometry"]
        kind, rings = geometry["type"], geometry["coordinates"]
        polygons = [rings] if kind == "Polygon" else rings
        oriented = [[clockwise_ring(ring, index == 0) for index, ring in enumerate(polygon)]
                    for polygon in polygons]
        coordinates = oriented[0] if kind == "Polygon" else oriented
        rendered.append({**feature, "geometry": {"type": kind, "coordinates": coordinates}})
    return rendered


def bavaria_page(release, metadata):
    import altair as alt
    st.header("Bavaria & grid")
    synthetic = metadata.get("data_status") == "synthetic"
    official_geography = not synthetic or metadata.get("geography", {}).get("source") == "BKG VG250"
    districts = load(release, "bi", "districts.csv")
    stock = load(release, "bi", "installed_capacity.csv")
    rows = districts.merge(stock, on="kreis_ags", validate="one_to_one")
    a, b, c = st.columns([1, 1.2, 1])
    region = a.selectbox("Administrative region", ["All regions", *sorted(rows.regierungsbezirk_name.unique())])
    if region != "All regions":
        rows = rows[rows.regierungsbezirk_name == region]
    selected_district = b.selectbox("District", ["All districts", *sorted(rows.district_label)], key=f"district_{region}")
    view = c.selectbox("Map metric", list(DISTRICT_FIELDS))
    if selected_district != "All districts":
        rows = rows[rows.district_label == selected_district]
    totals = district_metrics(rows)
    metrics([("Districts", str(totals["districts"])), ("PV gross", number(totals["pv_mwp"], " MWp")),
             ("Battery net", number(totals["battery_mw"], " MW")), ("Usable storage", number(totals["battery_mwh"], " MWh"))])

    field, title, scale = DISTRICT_FIELDS[view]
    values = rows.set_index("kreis_ags").to_dict("index")
    features = []
    geo = release.path("bi", "bavaria_kreise.geojson").stat()
    for feature in map_features(release, (geo.st_size, geo.st_mtime_ns)):
        ags = feature["properties"]["kreis_ags"]
        match = values.get(ags)
        attributes = {
            "label": f"{feature['properties']['kreis_name']} ({ags})",
            "region": feature["properties"].get("regierungsbezirk_name"),
            "district_type": feature["properties"].get("kreis_type"),
            "selected": match is not None,
            "value": None,
        }
        if match is not None:
            attributes.update({"label": match["district_label"], "region": match["regierungsbezirk_name"], "value": match[field],
                          "pv": match["pv_gross_mwp"], "battery": match["battery_net_mw"],
                          "storage": match["battery_usable_mwh"]})
        features.append({**feature, "properties": attributes})

    map_col, detail = st.columns([1.3, 1])
    with map_col:
        st.subheader(title)
        domain = [0, max(float(stock[field].max()), 1e-9)]
        # Keep null-valued districts in the projection so the grey fallback is drawn.
        template = alt.Chart(alt.Data(values=[])).mark_geoshape(
            stroke="#788B83", strokeWidth=.55, invalid=None
        ).encode(
            color=alt.condition(
                "!datum.properties.selected", alt.value("#D2D5D8"),
                alt.Color("properties.value:Q", title=title, scale=alt.Scale(domain=domain, scheme=scale),
                          legend=alt.Legend(format=",.1f")),
            ),
            tooltip=[
                alt.Tooltip("properties.label:N", title="District"),
                alt.Tooltip("properties.region:N", title="Administrative region"),
                alt.Tooltip("properties.district_type:N", title="District type"),
                alt.Tooltip("properties.pv:Q", title="PV MWp", format=",.2f"),
                alt.Tooltip("properties.battery:Q", title="Battery MW", format=",.2f"),
                alt.Tooltip("properties.storage:Q", title="Usable MWh", format=",.2f"),
            ],
        ).project(type="mercator").properties(height=440).configure_view(stroke=None).configure_legend(
            labelFontSize=12, titleFontSize=12, orient="bottom"
        ).to_dict()
        # Validate the small chart definition once per render. Keep nested GeoJSON
        # inside a layer so Streamlit does not flatten geometry into a table.
        layer = {key: template.pop(key) for key in ("data", "mark", "encoding", "projection")}
        layer["data"]["values"] = features
        template["layer"] = [layer]
        st.vega_lite_chart(spec=template, width="stretch")
        if selected_district != "All districts" or region != "All regions":
            st.caption("Grey districts are outside the selection. The colour scale stays fixed across filters.")
    with detail:
        st.subheader("District capacity")
        show_table(rows.sort_values(field, ascending=False), {"district_label": "District", "regierungsbezirk_name": "Region",
                   "kreis_type": "District type",
                   "pv_gross_mwp": "PV · MWp", "battery_net_mw": "Battery · MW", "battery_usable_mwh": "Storage · MWh"},
                   column_order=("District", "PV · MWp", "Battery · MW", "Storage · MWh"))
        st.subheader("Commissioned capacity")
        additions = load(release, "bi", "capacity_additions.csv")
        increments = additions[additions.kreis_ags.isin(values)].groupby(
            ["data_year", "period"], as_index=False)[["pv_gross_mwp", "battery_net_mw", "battery_usable_mwh"]].sum()
        show_table(increments, {"period": "Year", "pv_gross_mwp": "PV · MWp", "battery_net_mw": "Battery · MW",
                                "battery_usable_mwh": "Storage · MWh"})
    if synthetic:
        st.caption("Capacity and commissioning values are simulated. The 2026 row illustrates a partial year.")
    else:
        st.caption(f"MaStR snapshot {metadata['mastr_snapshot']}. The table marks partial commissioning years as YTD.")
    if official_geography:
        boundary = metadata.get("bkg_boundary_version") or metadata.get("geography", {}).get("boundary_date", "2025-01-01")
        st.caption(f"Boundaries as of {boundary}. © BKG (2026) dl-de/by-2-0. "
                   "Bavaria extract with selected attributes.")
        st.markdown("[BKG source and attribution](https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf) · "
                    "[MaStR data source](https://www.marktstammdatenregister.de/MaStR/Datendownload)")
    else:
        st.caption("The offline fixture uses synthetic district names and shapes.")
    redispatch(release, metadata)


def redispatch(release, metadata):
    import pandas as pd
    import altair as alt
    synthetic = metadata.get("data_status") == "synthetic"
    with st.expander("Redispatch and publication coverage"):
        state = load(release, "bi", "bavaria_pv_redispatch.csv").rename(columns={"pv_reduction_gwh": "Bavaria PV reductions (GWh)"})
        tso = load(release, "bi", "tso_coverage.csv")
        grid = state.merge(tso, on="month_start", how="outer").sort_values("month_start")
        grid["Month"] = pd.to_datetime(grid.month_start)
        available_years = sorted(grid.Month.dt.year.unique())
        year = st.selectbox("Redispatch year", ["All years", *available_years])
        if year != "All years":
            grid = grid[grid.Month.dt.year == year]
        coverage = grid["Bavaria PV reductions (GWh)"].notna()
        total = grid.loc[coverage, "Bavaria PV reductions (GWh)"].sum()
        metrics([("Bavaria PV reductions", number(total, " GWh")), ("Simulated Bavaria months" if synthetic else "Published Bavaria months", str(int(coverage.sum()))),
                 ("Published TSO rows", f"{grid.published_rows.sum():,.0f}")])
        show_chart(alt.Chart(grid[coverage].assign(Reduction=grid.loc[coverage, "Bavaria PV reductions (GWh)"])).mark_bar(color=AMBER).encode(
            x=alt.X("Month:T", title=None), y=alt.Y("Reduction:Q", title="GWh"),
            tooltip=[alt.Tooltip("Month:T", format="%b %Y"), alt.Tooltip("Reduction:Q", format=",.2f")],
        ), 225)
        st.caption("Redispatch is shown for Bavaria and the published TSO coverage area. District filters apply to capacity only.")
        if synthetic:
            st.caption("Simulated monthly values cover 2024–2026. December 2026 illustrates an incomplete window.")
        else:
            st.caption("Grid figures are published aggregates for Bavaria and the TSO coverage series. "
                       f"SMARD data through {metadata['redispatch_smard_through_month']}. "
                       f"Netztransparenz coverage through {metadata['redispatch_tso_through']}.")
        show_table(grid, {"month_start": "Month", "Bavaria PV reductions (GWh)": "Bavaria PV · GWh",
                          "published_rows": "TSO rows", "days_with_starts": "Days with starts", "calendar_window": "Window"})


def bankability_page(release, _metadata):
    import pandas as pd
    import altair as alt
    st.header("Battery economics")
    annual = load(release, "bankability", "annual_comparison.csv")
    periods = {"2024–2025 · evaluation": [2024, 2025]}
    if 2026 in annual.market_year.values:
        periods = {"2025–2026 · comparison": [2025, 2026], **periods}
    periods.update({f"{row.market_year} · {row.year_role}": [row.market_year]
                    for row in annual.sort_values("market_year").itertuples()})
    period = st.selectbox("Battery period", list(periods))
    sample = annual[annual.market_year.isin(periods[period])]
    values = bankability_metrics(sample)
    metrics([("PV operating cash / year", currency(values["pv_operating"])),
             ("PV + battery operating cash / year", currency(values["hybrid_operating"])),
             ("Operating uplift / year", currency(values["operating_delta"], True)),
             ("Delta after capital recovery / year", currency(values["after_capital_delta"], True))])
    st.caption("Selected-year arithmetic mean. 2023 sets the dispatch rule. 2022 applies it retrospectively.")
    left, right = st.columns([1.05, 1])
    with left:
        st.subheader("Operating uplift and capital recovery")
        components = {
            "Battery sales": sample.battery_revenue_eur.mean(),
            "PV sales displaced": sample.delta_direct_pv_revenue_eur.mean(),
            "Battery wear": -sample.battery_wear_eur.mean(),
            "Battery fixed OPEX": -sample.battery_fixed_opex_eur.mean(),
            "Annual capital recovery": -values["capital_recovery"],
        }
        chart = pd.DataFrame(components.items(), columns=["Component", "EUR"])
        show_chart(alt.Chart(chart).mark_bar(cornerRadius=3).encode(
            y=alt.Y("Component:N", sort=list(components), title=None),
            x=alt.X("EUR:Q", title="€ per year"),
            color=alt.condition("datum.EUR >= 0", alt.value(GREEN), alt.value(AMBER)),
            tooltip=["Component:N", alt.Tooltip("EUR:Q", format=",.2f")],
        ))
    with right:
        st.subheader("Energy and cash flow by year")
        show_table(sample, {"market_year": "Year", "pv_battery_charge_mwh": "Charged MWh",
                            "battery_discharge_mwh": "Discharged MWh", "battery_losses_mwh": "Loss MWh",
                            "delta_operating_eur": "Operating uplift €", "delta_after_capital_recovery_eur": "After capital €"})
    with st.expander("Battery assumptions and sensitivity"):
        config = load(release, "bankability", "assumptions.json")
        pv, battery, grid, econ = (config[key] for key in ("pv", "battery", "grid", "economics"))
        st.write(
            f"{pv['nominal_mwp']:g} MWp modeled PV near Straubing, shared {grid['export_limit_mw']:g} MW export limit. "
            f"The {battery['charge_mw_ac']:g} MW / {battery['usable_soc_mwh']:g} MWh battery charges from PV only, "
            f"with {battery['round_trip_efficiency']:.0%} AC round-trip efficiency and zero overnight SOC."
        )
        st.write(
            f"Battery CAPEX €{battery['capex_eur_per_usable_kwh']:g}/usable kWh. Fixed OPEX "
            f"€{battery['fixed_opex_eur_year']:,.0f}/year and wear €{battery['wear_eur_per_discharged_mwh']:g}/discharged MWh. "
            f"Annual capital recovery uses {econ['battery_life_years']} years and {econ['capital_recovery_rate']:.0%}."
        )
        st.caption("Merchant day-ahead scenario. Sensitivities use the two evaluation years and the frozen dispatch rule.")
        sensitivity = load(release, "bankability", "sensitivity_2024_2025.csv")
        show_table(sensitivity, {"case_id": "Case", "average_annual_operating_delta_eur": "Operating uplift €/year",
                                 "average_annual_after_capital_delta_eur": "After capital €/year"})


def procurement_page(release, _metadata):
    import altair as alt
    st.header("Procurement")
    summary = load(release, "procurement", "period_comparison.csv")
    available = summary.period_id.unique()
    periods = [period for period in ("2025–2026", "2024–2025") if period in available]
    periods += sorted(set(available) - set(periods))
    period = st.selectbox("Procurement period", periods)
    selected = procurement_metrics(summary, period)
    selected["Strategy"] = selected.scenario.map(STRATEGIES)
    cheapest = selected.loc[selected.computed_eur_mwh.idxmin()]
    tail = selected.loc[selected.p95_daily_comparison_eur.idxmin()]
    spot = selected.loc[selected.scenario == "spot"].iloc[0]
    metrics([("Lowest average cost", currency(cheapest.computed_eur_mwh) + "/MWh"),
             ("Lowest P95 daily cost", currency(tail.p95_daily_comparison_eur)),
             ("Common demand", f"{spot.demand_mwh:,.0f} MWh"),
             ("Days compared", f"{spot.days:,}")])
    st.caption(f"{cheapest.Strategy} led on average cost. {tail.Strategy} led on P95, the 95th percentile of daily cost.")
    chart, table = st.columns([1, 1.3])
    with chart:
        st.subheader("Average and expensive-day costs")
        show_chart(alt.Chart(selected).mark_circle(size=215, opacity=1).encode(
            x=alt.X("computed_eur_mwh:Q", title="Average €/MWh", scale=alt.Scale(zero=False, padding=24)),
            y=alt.Y("p95_daily_comparison_eur:Q", title="P95 €/day", scale=alt.Scale(zero=False, padding=24)),
            color=alt.Color("Strategy:N", scale=alt.Scale(domain=list(STRATEGIES.values()), range=[MUTED, BLUE, GREEN])),
            tooltip=["Strategy:N", alt.Tooltip("computed_eur_mwh:Q", title="Average €/MWh", format=",.2f"),
                     alt.Tooltip("p95_daily_comparison_eur:Q", title="P95 €/day", format=",.2f")],
        ), 270)
    with table:
        st.subheader("Strategy comparison")
        selected["hedge_percent"] = selected.computed_hedged_share * 100
        show_table(selected, {"Strategy": "Strategy", "comparison_cost_eur": "Total €",
                              "computed_eur_mwh": "Average €/MWh", "delta_to_spot_eur": "vs spot €",
                              "p95_daily_comparison_eur": "P95 €/day",
                              "hedge_percent": "Hedged %", "peak_import_mw": "Peak MW", "shifted_mwh": "Shifted MWh"})
    with st.expander("Contract and flexibility assumptions"):
        config = load(release, "procurement", "assumptions.json")
        ppa, flex, plant = (config[key] for key in ("ppa", "flexibility", "plant"))
        st.write(f"The synthetic plant draws {plant['base_mw']:g} MW continuously and "
                 f"adds {plant['weekday_extra_mw']:g} MW on weekdays. The PPA price is "
                 f"€{ppa['strike_eur_mwh']:g}/MWh for a physical {ppa['block_mw']:g} MW block. The residual is settled at spot.")
        st.write(f"Flex runs on weekdays, moving up to {flex['shift_max_mwh_per_day']:g} MWh/day "
                 f"into the earlier window at €{flex['marginal_cost_eur_mwh']:g}/MWh shifted. "
                 f"The import limit is {plant['site_import_limit_mw']:g} MW.")
        st.caption("P95 is calculated from daily costs in each period. Prices cover wholesale energy and the modeled variable "
                   "flexibility cost. Grid charges, demand charges, fixed costs and taxes are outside this comparison.")
        thresholds = load(release, "procurement", "ppa_break_even.csv")
        show_table(thresholds, {"period_id": "Period", "ppa_breakeven_vs_spot_eur_mwh": "PPA parity vs spot €/MWh",
                                "ppa_breakeven_vs_spot_flex_eur_mwh": "PPA parity vs flexibility €/MWh"})
        sensitivity = load(release, "procurement", "sensitivity_2024_2025.csv")
        show_table(sensitivity, {"case_id": "Sensitivity case · 2024–2025", "delta_to_spot_eur": "vs spot €",
                                 "p95_daily_comparison_eur": "P95 €/day", "peak_import_mw": "Peak MW"})


@st.cache_resource(show_spinner=False)
def warm_chart_libraries():
    # Only import libraries here. No Streamlit calls or session data on the worker.
    from importlib import import_module
    from threading import Thread

    def preload():
        import_module("pandas")
        import_module("altair")

    worker = Thread(target=preload, name="chart-imports", daemon=True)
    worker.start()
    return worker


def findings_page():
    docs = Path(__file__).resolve().parents[1] / "docs"
    with st.container(key="project_findings"):
        findings = (docs / "PROJECT_FINDINGS.md").read_text(encoding="utf-8")
        for section in ("year-close", "quarterly"):
            findings = findings.replace(f"<!-- {section}:start -->", "").replace(f"<!-- {section}:end -->", "")
        st.markdown(findings)
        with st.expander("Read the methodology and 2026 year-close checklist"):
            st.markdown((docs / "PROJECT_METHODS.md").read_text(encoding="utf-8"))


def daily_prices_page(release, metadata):
    from price_explorer import render_price_explorer
    render_price_explorer(release, load, metrics, show_chart, metadata)


def render():
    pages = {
        "Market": market_page,
        "Day & week prices": daily_prices_page,
        "Bavaria & grid": bavaria_page,
        "Battery economics": bankability_page,
        "Procurement": procurement_page,
    }
    findings = "Project findings"
    annual = "2026 vs 2025"
    quarterly = "Quarterly updates"
    lab = "Battery Decision Lab"
    warning = "Negative-price early warning"
    section = st.segmented_control(
        "Section", [findings, annual, *pages, warning, lab, quarterly], default=findings, required=True,
        label_visibility="collapsed", key="section", wrap=True, bind="query-params",
    )
    if section == findings:
        findings_page()
        warm_chart_libraries()
        return
    if section == annual:
        from annual_comparison import render_annual_comparison
        render_annual_comparison(show_chart)
        return
    if section == quarterly:
        from quarterly_updates import render_quarterly_updates
        render_quarterly_updates(show_chart)
        return

    release = current_release()
    try:
        demo_metadata = load(release, "bi", "bi_manifest.json")
        if section == warning:
            from early_warning import render_early_warning

            render_early_warning(release, show_chart)
            return
        if section == lab:
            from battery_decision_lab import render_battery_decision_lab

            render_battery_decision_lab(release, demo_metadata, show_chart)
            return
        if demo_metadata.get("data_status") == "synthetic":
            geography = (
                "The map uses official Bavarian district boundaries and names from BKG."
                if demo_metadata.get("geography", {}).get("source") == "BKG VG250"
                else "This offline fixture also uses illustrative district names and shapes."
            )
            st.info(f"Synthetic portfolio data for prices, capacity, Redispatch and financial scenarios. {geography}")
        elif section != "Day & week prices":
            market_years = demo_metadata.get("market_years", "2022–2025")
            st.caption(f"Shared release {release.version} · Historical market {market_years} · Local demo")
        pages[section](release, demo_metadata)
    except FileNotFoundError as error:
        st.error(f"Shared release file unavailable. Check the project data folder. {error.filename or error}")


render()
st.caption("Dashboard v1.1")
