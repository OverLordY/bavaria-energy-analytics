"""Display local solar irradiance against hourly prices for the entire DE–LU zone."""

from calendar import monthrange
from datetime import timedelta

import altair as alt
import pandas as pd
import streamlit as st

WEATHER_FILE = "forchheim_ghi_hourly.csv"
WEATHER_MANIFEST = "forchheim_ghi_manifest.json"
GHI = "ghi_wm2"
PRICE = "price_eur_mwh"
BRIGHT_WM2 = 300
BERLIN = "Europe/Berlin"


def paired_hours(prices, weather):
    weather = weather.assign(start_utc=pd.to_datetime(weather.start_utc, utc=True))
    hourly = prices.loc[prices.resolution_minutes == 60, ["start_utc", PRICE]]
    return weather.merge(hourly, on="start_utc", how="left", validate="one_to_one")


def summarize(rows):
    paired = rows.dropna(subset=[GHI, PRICE])
    negative = paired[PRICE].lt(0)
    bright = paired[GHI].ge(BRIGHT_WM2)
    high_negative = (negative & bright).sum()
    return {
        "Paired hours": len(paired),
        "Negative hours": int(negative.sum()),
        "Hours ≥ 300 W/m²": int(bright.sum()),
        "Negative hours ≥ 300 W/m²": int(high_negative),
        "Negative hours with ≥ 300 W/m² (%)": round(100 * high_negative / negative.sum(), 2) if negative.any() else None,
    }


def matching_periods(rows):
    local = rows.start_utc.dt.tz_convert(BERLIN)
    years = sorted(local.dt.year.unique())[-2:]
    if len(years) < 2:
        return pd.DataFrame()
    month_day = local.dt.month * 100 + local.dt.day
    available = [month_day[local.dt.year == year] for year in years]
    first = max(values.min() for values in available)
    last = min(values.max() for values in available)
    records = []
    for year in years:
        selected = (local.dt.year == year) & month_day.between(first, last)
        if selected.any():
            records.append({
                "Period": f"{local[selected].min():%d %b} – {local[selected].max():%d %b %Y}",
                **summarize(rows.loc[selected]),
            })
    return pd.DataFrame(records)


def month_cells(rows, start, end):
    hours = pd.date_range(pd.Timestamp(start, tz=BERLIN), pd.Timestamp(end, tz=BERLIN),
                          freq="h", inclusive="left", name="start_utc")
    selected = rows.set_index("start_utc").reindex(hours.tz_convert("UTC"))
    local = selected.index.tz_convert(BERLIN)
    selected = selected.assign(day=local.strftime("%d %b"), hour=local.strftime("%H:00"),
                               negative=selected[PRICE].lt(0),
                               paired=selected[[GHI, PRICE]].notna().all(axis=1))
    cells = selected.groupby(["day", "hour"]).agg(
        expected=(GHI, "size"), irradiance=(GHI, "mean"), irradiance_hours=(GHI, "count"),
        price_hours=(PRICE, "count"), min_price=(PRICE, "min"),
        paired_hours=("paired", "sum"), negative_hours=("negative", "sum"),
    )
    grid = pd.MultiIndex.from_product(
        [pd.date_range(start, end, inclusive="left").strftime("%d %b"), [f"{i:02d}:00" for i in range(24)]],
        names=["day", "hour"],
    )
    cells = cells.reindex(grid).reset_index()
    counts = ["expected", "irradiance_hours", "price_hours", "paired_hours", "negative_hours"]
    cells[counts] = cells[counts].fillna(0).astype(int)
    return cells


def solar_chart(cells):
    hours = cells.hour.unique().tolist()
    base = alt.Chart(cells).encode(
        x=alt.X("hour:N", sort=hours, axis=alt.Axis(values=hours[::3], labelAngle=0,
                                                  title="Local delivery hour (Europe/Berlin)")),
        y=alt.Y("day:N", sort=cells.day.unique().tolist(), title="Delivery day"),
        tooltip=[
            alt.Tooltip("day:N", title="Delivery day"),
            alt.Tooltip("hour:N", title="Local hour"),
            alt.Tooltip("irradiance:Q", title="Irradiance (W/m²)", format=".1f"),
            alt.Tooltip("min_price:Q", title="Minimum day-ahead price (€/MWh)", format=".4~f"),
            alt.Tooltip("negative_hours:Q", title="Negative-price hours"),
            alt.Tooltip("paired_hours:Q", title="Paired hours"),
            alt.Tooltip("expected:Q", title="Expected hours"),
        ],
    )
    missing = base.transform_filter(alt.datum.irradiance_hours == 0).mark_rect(
        stroke="#FFFFFF", strokeWidth=0.5).encode(
        color=alt.condition(alt.datum.expected == 0, alt.value("#EDF0F1"), alt.value("#A1ADB0")))
    irradiance = base.transform_filter(alt.datum.irradiance_hours > 0).mark_rect(
        stroke="#FFFFFF", strokeWidth=0.5).encode(
        color=alt.Color("irradiance:Q", title="Solar irradiance (W/m²)",
                        scale=alt.Scale(domain=[0, 1000], range=["#FFF9E8", "#D1770B"], clamp=True)))
    negative = base.transform_filter(alt.datum.negative_hours > 0).mark_rect(
        fillOpacity=0, stroke="#542484", strokeWidth=2)
    return missing + irradiance + negative


def render_solar_overlap(release, prices, date_box, show_chart, *, synthetic):
    manifest = release.read("weather", WEATHER_MANIFEST)
    expected_status = "synthetic" if synthetic else "historical_satellite_estimate"
    if manifest.get("data_status") != expected_status:
        st.error("Solar and price data must come from the same type of release.")
        return
    weather = release.read("weather", WEATHER_FILE)
    rows = paired_hours(prices, weather)
    dates = rows.start_utc.dt.tz_convert(BERLIN).dt.date
    bright_negative_dates = dates[rows[PRICE].lt(0) & rows[GHI].ge(BRIGHT_WM2)]
    default_date = bright_negative_dates.max() if not bright_negative_dates.empty else dates.max()
    anchor = date_box.date_input("Date in the month", default_date, min_value=dates.min(),
                                 max_value=dates.max(), key="solar_date")
    st.subheader("Solar irradiance and negative prices")
    st.caption(f"{manifest['location']} · {manifest['source']}. Coverage through {dates.max():%d %b %Y}.")
    if anchor is None:
        return

    start = anchor.replace(day=1)
    days = monthrange(anchor.year, anchor.month)[1]
    end = start + timedelta(days=days)
    selected = rows.loc[dates.ge(start) & dates.lt(end)]
    summary = summarize(selected)
    cells = month_cells(rows, start, end)
    a, b, c = st.columns(3)
    a.metric("Paired delivery hours", f"{summary['Paired hours']} / {cells.expected.sum()}", border=True)
    b.metric("Negative-price hours with weather", summary["Negative hours"], border=True)
    c.metric("Also at least 300 W/m²", summary["Negative hours ≥ 300 W/m²"], border=True)
    show_chart(solar_chart(cells), height=days * 14)
    st.caption("Orange intensity shows horizontal irradiance. A purple border marks a negative DE–LU price. "
               "Grey is missing irradiance. The repeated autumn hour includes both deliveries.")

    summary_by_year = matching_periods(rows)
    if not summary_by_year.empty:
        st.subheader("Negative prices and irradiance over matching dates")
        st.dataframe(summary_by_year, hide_index=True, width="stretch")
    if synthetic:
        st.caption("Prices and irradiance in this view are synthetic. 300 W/m² is a descriptive threshold.")
        st.markdown("[Historical results on GitHub](https://github.com/OverLordY/bavaria-energy-analytics"
                    "#historical-solar-overlap-near-forchheim)")
    else:
        st.caption("300 W/m² is a descriptive threshold. The comparison uses hourly prices and satellite-based estimates "
                   "of local irradiance. Wind, demand and other conditions also affect the zonal price.")
        st.markdown("[EUMETSAT SARAH-3](https://doi.org/10.5676/EUM_SAF_CM/SARAH/V003) · "
                    "[Archive and hourly timestamps](https://open-meteo.com/en/docs/satellite-radiation-api)")
