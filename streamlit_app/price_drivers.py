"""Show how DE–LU negative prices coincided with German power conditions."""

from datetime import date

import altair as alt
import pandas as pd
import streamlit as st

from driver_calendar import render_time_comparison

MODULE = "price-drivers"
MANIFEST = "price_driver_manifest.json"
GROUPS = "price_driver_groups.csv"
HOURS = "price_driver_hours.csv"
MIN_GROUP_HOURS = 30
RESIDUAL_EDGES_GW = (-float("inf"), -10, -5, 0, 5, 10, 15, 20, float("inf"))
RESIDUAL_LABELS = ("Below −10", "−10 to <−5", "−5 to <0", "0 to <5",
                   "5 to <10", "10 to <15", "15 to <20", "20 or above")


def comparison_chart(rows, show_chart, *, row_title="Conditions"):
    view = rows.assign(cell_label=[
        f"{share:.1f}% · {negative}/{hours:,}" + (f" · <{MIN_GROUP_HOURS} h" if hours < MIN_GROUP_HOURS else "")
        if hours else "— · 0 h"
        for hours, negative, share in zip(rows.hours, rows.negative_hours, rows.negative_share_pct, strict=True)
    ])
    order = rows.condition.unique().tolist()
    chart = alt.Chart(view).encode(
        x=alt.X("delivery_year:O", title=None, axis=alt.Axis(labelAngle=0, orient="top")),
        y=alt.Y("condition:N", title=row_title, sort=order, axis=alt.Axis(labelLimit=280)),
        tooltip=[
            alt.Tooltip("delivery_year:O", title="Delivery year"),
            alt.Tooltip("condition:N", title=row_title),
            alt.Tooltip("negative_share_pct:Q", title="Negative-price share (%)", format=".2f"),
            alt.Tooltip("negative_hours:Q", title="Negative-price hours"),
            alt.Tooltip("hours:Q", title="Hours in group"),
        ],
    )
    cells = chart.mark_rect(stroke="white", strokeWidth=2).encode(
        color=alt.condition(
            alt.datum.hours == 0,
            alt.value("#EDF0F1"),
            alt.Color("negative_share_pct:Q", title="Negative-price share (%)",
                      scale=alt.Scale(domain=[0, 100], range=["#EFE9F8", "#572782"])),
        ),
    )
    labels = chart.mark_text(fontSize=13).encode(
        text="cell_label:N",
        color=alt.condition(alt.datum.negative_share_pct >= 62, alt.value("white"), alt.value("#1A1029")),
    )
    show_chart(cells + labels, height=40 * len(order))


def summarize_conditions(rows):
    minimum = rows.groupby("condition").hours.transform("min")
    contenders = rows.loc[minimum >= MIN_GROUP_HOURS].sort_values(
        ["delivery_year", "negative_share_pct", "hours"], ascending=[True, False, False])
    if not contenders.empty:
        leaders = contenders.drop_duplicates("delivery_year")
        highlights = " · ".join(
            f"**{row.delivery_year}** {row.condition.lower()} ({row.negative_hours}/{row.hours}, "
            f"{row.negative_share_pct:.1f}%)" for row in leaders.itertuples(index=False)
        )
        st.markdown(f"Highest observed shares among groups with at least {MIN_GROUP_HOURS} hours in each year. {highlights}.")


def residual_load_groups(hours, clock):
    selected = hours.dropna(subset=["residual_load_gw", "price_eur_mwh"])
    if clock == "12:00–18:00":
        selected = selected.loc[selected.delivery_hour.between(12, 17)]
    bands = pd.cut(selected.residual_load_gw, bins=RESIDUAL_EDGES_GW, labels=RESIDUAL_LABELS, right=False)
    grouped = (
        selected.assign(condition=bands, negative=selected.price_eur_mwh.lt(0))
        .groupby(["condition", "delivery_year"], observed=False)
        .agg(hours=("negative", "size"), negative_hours=("negative", "sum"))
        .reset_index()
    )
    grouped["negative_share_pct"] = 100 * grouped.negative_hours.div(grouped.hours.where(grouped.hours > 0))
    return grouped


def render_residual_load(hours, clock, show_chart, *, synthetic):
    st.subheader("Residual load and negative prices")
    st.caption("German grid load minus German PV and onshore and offshore wind, in GW. "
               f"Delivery hours: {clock}. Both years use the same fixed bands.")
    groups = residual_load_groups(hours, clock)
    observed = groups.loc[groups.hours > 0]
    by_share = observed.sort_values(["negative_share_pct", "hours"], ascending=False)
    by_count = observed.sort_values(["negative_hours", "hours"], ascending=False)
    rates = by_share.drop_duplicates("delivery_year").sort_values("delivery_year")
    counts = by_count.drop_duplicates("delivery_year").sort_values("delivery_year")
    share_detail = " · ".join(
        f"{row.delivery_year} {row.condition.lower()} GW ({row.negative_hours}/{row.hours}, {row.negative_share_pct:.1f}%)"
        for row in rates.itertuples(index=False)
    )
    count_detail = " · ".join(
        f"{row.delivery_year} {row.condition.lower()} GW ({row.negative_hours} negative hours)"
        for row in counts.itertuples(index=False)
    )
    st.markdown(f"**Highest negative-price share.** {share_detail}.")
    st.markdown(f"**Most negative-price hours.** {count_detail}.")
    comparison_chart(groups, show_chart, row_title="Residual load (GW)")
    st.caption("Each tile shows negative-price hours divided by priced hours in that band. "
               "The solar input selector above applies to the combinations chart.")
    if synthetic:
        st.caption("Residual load uses the same synthetic generation and demand as the rest of Price drivers.")
        st.markdown("[Historical residual-load results on GitHub](https://github.com/OverLordY/bavaria-energy-analytics"
                    "#historical-residual-load-and-negative-prices)")
    else:
        st.markdown("[SMARD definition of residual load](https://www.smard.de/page/en/wiki-article/6138/6036/electricity-consumption)")


def inspect_hours(rows, latest):
    with st.expander("Hourly prices, generation and demand"):
        dates = pd.to_datetime(rows.delivery_date).dt.date
        negative = rows.price_eur_mwh.lt(0) & dates.map(lambda value: value.year == latest.year)
        default = dates.loc[negative].value_counts().idxmax() if negative.any() else latest
        day = st.date_input("Delivery day", default, min_value=dates.min(), max_value=dates.max(), key="driver_date")
        selected = rows.loc[dates.eq(day)]
        if selected.empty:
            st.info("Select a day within the matched periods shown above.")
            return
        delivery = pd.to_datetime(selected.start_utc, utc=True).dt.tz_convert("Europe/Berlin")
        display = selected.assign(delivery=delivery.dt.strftime("%H:%M %Z"), negative=selected.price_eur_mwh.lt(0))
        fields = {
            "delivery": "Local delivery", "price_eur_mwh": "Price (€/MWh)", "negative": "Negative price",
            "pv_gw": "PV (GW)", "wind_onshore_gw": "Onshore wind (GW)", "wind_offshore_gw": "Offshore wind (GW)",
            "wind_gw": "Total wind (GW)", "demand_gw": "Grid load (GW)",
            "residual_load_gw": "Residual load (GW)", "ghi_wm2": "Forchheim GHI (W/m²)",
        }
        st.dataframe(display[list(fields)].rename(columns=fields).round(3), hide_index=True, width="stretch")


def render_price_drivers(release, show_chart, *, synthetic=False):
    metadata = release.read(MODULE, MANIFEST)
    if metadata.get("data_status") != ("synthetic" if synthetic else "historical"):
        st.error("Price-driver inputs must match the release type.")
        return
    periods = [date.fromisoformat(metadata[field]) for field in ("prior_from", "prior_through", "current_from",
                                                               "delivery_through")]
    earlier, prior_end, current, latest = periods
    st.subheader("Solar, wind and demand during negative prices")
    source_label = "Synthetic hourly DE–LU prices and German power inputs" if synthetic else (
        "Hourly DE–LU prices and German SMARD grid data"
    )
    st.caption(f"{earlier:%d %b}–{prior_end:%d %b %Y} and {current:%d %b}–{latest:%d %b %Y} · "
               f"{source_label} · Europe/Berlin")
    solar_box, time_box = st.columns(2)
    proxy = solar_box.radio("Solar input", ["German PV", "Forchheim irradiance"], horizontal=True)
    clock = time_box.radio("Delivery hours", ["All hours", "12:00–18:00"], horizontal=True)
    cutoff = next(item for item in metadata["thresholds"] if item["solar_proxy"] == proxy)
    unit = "GW" if proxy == "German PV" else "W/m²"
    st.caption(f"High solar ≥ {cutoff['sun_p75']:,.2f} {unit} · High wind ≥ {cutoff['wind_p75']:,.2f} GW · "
               f"Low grid load ≤ {cutoff['demand_p25']:,.2f} GW. Cutoffs use the same pooled hours in both years.")

    groups = release.read(MODULE, GROUPS)
    rows = groups.loc[groups.solar_proxy.eq(proxy) & groups.clock_window.eq(clock)].copy()
    rows["condition"] = (rows.high_sun.map({True: "High sun", False: "Lower sun"}) + " · "
                         + rows.high_wind.map({True: "high wind", False: "lower wind"}) + " · "
                         + rows.low_demand.map({True: "low demand", False: "higher demand"}))
    comparison_chart(rows, show_chart)
    st.caption("Tiles show the share and the number of negative-price hours out of all hours in each group. "
               "Small groups can have extreme shares.")
    summarize_conditions(rows)
    hours = release.read(MODULE, HOURS)
    hours["residual_load_gw"] = (hours.demand_gw - hours.pv_gw - hours.wind_gw).round(9)
    render_residual_load(hours, clock, show_chart, synthetic=synthetic)
    render_time_comparison(hours, clock, (earlier.year, latest.year), show_chart)
    inspect_hours(hours, latest)
    st.caption("Wind is onshore plus offshore generation. Demand is German grid load.")
    if synthetic:
        st.caption("Price, generation, grid load and irradiance in this view are synthetic.")
        st.markdown("[Historical results on GitHub](https://github.com/OverLordY/bavaria-energy-analytics"
                    "#historical-solar-wind-and-demand)")
    else:
        st.caption("The patterns describe historical co-occurrence for the DE–LU price zone.")
        st.markdown("[SMARD generation and consumption](https://www.smard.de/en/electricity-market-explained-generation-and-consumption-204522)")
