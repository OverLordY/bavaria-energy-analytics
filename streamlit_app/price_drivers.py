"""Show how DE–LU negative prices coincided with German power conditions."""

from datetime import date

import altair as alt
import pandas as pd
import streamlit as st

MODULE = "price-drivers"
MANIFEST = "price_driver_manifest.json"
GROUPS = "price_driver_groups.csv"
HOURS = "price_driver_hours.csv"
MIN_GROUP_HOURS = 30


def combination_chart(rows, show_chart):
    chart = alt.Chart(rows).encode(
        x=alt.X("delivery_year:O", title=None, axis=alt.Axis(labelAngle=0, orient="top")),
        y=alt.Y("condition:N", title=None, sort=rows.condition.unique().tolist(), axis=alt.Axis(labelLimit=280)),
        tooltip=[
            alt.Tooltip("delivery_year:O", title="Delivery year"),
            alt.Tooltip("condition:N", title="Conditions"),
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
    show_chart(cells + labels, height=320)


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


def inspect_hours(release, latest):
    with st.expander("Hourly prices, generation and demand"):
        rows = release.read(MODULE, HOURS)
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
            "wind_gw": "Total wind (GW)", "demand_gw": "Grid load (GW)", "ghi_wm2": "Forchheim GHI (W/m²)",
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
    rows["cell_label"] = [
        f"{share:.1f}% · {negative}/{hours:,}" + (f" · <{MIN_GROUP_HOURS} h" if hours < MIN_GROUP_HOURS else "")
        if hours else "— · 0 h"
        for hours, negative, share in zip(rows.hours, rows.negative_hours, rows.negative_share_pct, strict=True)
    ]
    combination_chart(rows, show_chart)
    st.caption("Tiles show the share and the number of negative-price hours out of all hours in each group. "
               "Small groups can have extreme shares.")
    summarize_conditions(rows)
    inspect_hours(release, latest)
    st.caption("Wind is onshore plus offshore generation. Demand is German grid load.")
    if synthetic:
        st.caption("Price, generation, grid load and irradiance in this view are synthetic.")
        st.markdown("[Historical results on GitHub](https://github.com/OverLordY/bavaria-energy-analytics"
                    "#historical-solar-wind-and-demand)")
    else:
        st.caption("The patterns describe historical co-occurrence for the DE–LU price zone.")
        st.markdown("[SMARD generation and consumption](https://www.smard.de/en/electricity-market-explained-generation-and-consumption-204522)")
