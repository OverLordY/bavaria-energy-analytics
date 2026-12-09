"""Explore local, verified quarterly comparisons."""

from calendar import month_abbr
from datetime import date, timedelta
import os
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from data import (
    PROJECT, QUARTER_CALENDAR as CALENDAR, QUARTER_DAILY as DAILY, QUARTER_DRIVERS as DRIVERS,
    QUARTER_HOURS as HOURS, QUARTER_MANIFEST as MANIFEST, checked_quarter_artifact as checked,
    quarterly_daily, read_json,
)
from driver_calendar import METRICS, calendar_chart

DAILY_FIELDS = {
    "Forchheim irradiance": ("ghi_wm2", "Daily mean irradiance (W/m²)"),
    "German residual load": ("residual_gw", "Daily mean residual load (GW)"),
}
YEARS = (2026, 2027)


def releases():
    selected = os.environ.get("BAVARIA_QUARTER_ROOT")
    if selected:
        root = Path(selected).resolve()
        return {root: read_json(root / MANIFEST)}
    roots = PROJECT / "data/local"
    manifests = sorted(
        (*roots.glob(f"quarterly/*/{MANIFEST}"), *roots.glob(f"quarterly-rehearsal/*/{MANIFEST}")),
        key=lambda path: path.parent.name, reverse=True,
    )
    found = {path.parent: read_json(path) for path in manifests}
    return dict(sorted(found.items(), key=lambda item: (
        item[1]["quarter"], item[1]["data_status"] == "historical"), reverse=True))


def quarter_data(root, manifest):
    hashes = manifest["sha256"]
    drivers = read_json(checked(root, DRIVERS, hashes))
    if drivers["data_status"] != manifest["data_status"]:
        raise ValueError("The quarterly release and Price drivers have different data types.")
    if DAILY in hashes:
        daily = pd.read_csv(checked(root, DAILY, hashes), parse_dates=["delivery_date"])
    else:
        hours = pd.read_csv(checked(root, HOURS, hashes), parse_dates=["delivery_date"])
        daily = quarterly_daily(hours)
    calendar = pd.read_csv(checked(root, CALENDAR, hashes))
    summary = pd.DataFrame(drivers["coverage"]).set_index("delivery_year").loc[list(YEARS)]
    if summary.price_hours.to_dict() != {int(year): value for year, value in manifest["matched_driver_hours"].items()}:
        raise ValueError("Priced-hour coverage does not match the quarterly manifest.")
    return summary, daily, calendar


def label(root, manifest):
    status = "Historical" if manifest["data_status"] == "historical" else "Synthetic"
    return f"Q{manifest['quarter']} 2027 vs Q{manifest['quarter']} 2026 · {status} · {root.name}"


def period(manifest, prefix):
    first = date.fromisoformat(manifest[f"{prefix}from"])
    last = date.fromisoformat(manifest[f"{prefix}to_exclusive"]) - timedelta(days=1)
    return f"{first:%d %b %Y}–{last:%d %b %Y}"


def summary_table(summary):
    rows = {
        "Priced delivery time (h)": "price_hours",
        "Negative-price time (h)": "negative_hours",
        "Forchheim irradiance ≥300 W/m² (h)": "ghi_ge_300_hours",
        "Negative price and irradiance ≥300 W/m² (h)": "negative_and_ghi_ge_300_hours",
        "Mean German residual load (GW)": "mean_residual_gw",
    }
    data = summary[list(rows.values())].T
    data.index = list(rows)
    data.columns = [str(year) for year in YEARS]
    data["Change"] = data["2027"] - data["2026"]
    data = data.rename_axis("Metric").reset_index().round(2)
    st.dataframe(data, hide_index=True, width="stretch", column_config={
        column: st.column_config.NumberColumn(format="localized") for column in ("2026", "2027", "Change")
    })


def monthly_prices(calendar, colors, show_chart):
    monthly = calendar.assign(month=calendar.delivery_month.map(dict(enumerate(month_abbr))))
    values = monthly.groupby("month", sort=False)[[f"negative_hours_{year}" for year in YEARS]].sum()
    values.columns = [str(year) for year in YEARS]
    bars = values.rename_axis("Month").reset_index().melt("Month", var_name="Year", value_name="Hours")
    base = alt.Chart(bars).encode(
        x=alt.X("Month:N", sort=values.index.tolist(), title=None),
        xOffset=alt.XOffset("Year:N"),
        y=alt.Y("Hours:Q", title="Negative-price hours", scale=alt.Scale(domainMin=0),
                axis=alt.Axis(tickMinStep=1)),
        color=colors,
        tooltip=["Month:N", "Year:N", alt.Tooltip("Hours:Q", title="Negative-price hours", format="d")],
    )
    show_chart(base.mark_bar(size=24) + base.mark_text(dy=-8).encode(text=alt.Text("Hours:Q", format="d")), 215)


def daily_weather_and_load(daily, colors, show_chart):
    metric = st.radio("Daily series", list(DAILY_FIELDS), horizontal=True, key="quarter_daily_metric")
    value, unit = DAILY_FIELDS[metric]
    daily = daily.assign(
        aligned_date=daily.delivery_date.map(lambda day: day.replace(year=2027)),
        Date=daily.delivery_date.dt.strftime("%d %b %Y"),
        Year=daily.delivery_year.astype(str),
    )
    show_chart(alt.Chart(daily).mark_line(strokeWidth=2).encode(
        x=alt.X("aligned_date:T", title=None, axis=alt.Axis(format="%d %b", tickCount=5)),
        y=alt.Y(f"{value}:Q", title=unit, scale=alt.Scale(zero=value == "ghi_wm2")),
        color=colors,
        tooltip=["Date:N", alt.Tooltip(f"{value}:Q", title=unit, format=".2f")],
    ), 215)


def heatmap(calendar, show_chart):
    st.subheader("Month × hour")
    metric = st.radio("Heatmap metric", list(METRICS), horizontal=True, key="quarter_heatmap_metric")
    field, unit = METRICS[metric]
    change = f"{field}_change"
    rows = calendar.sort_values(["delivery_month", "delivery_hour"]).assign(
        month_label=lambda data: data.delivery_month.map(dict(enumerate(month_abbr))),
        hour_label=lambda data: data.delivery_hour.map(lambda hour: f"{hour:02d}:00"),
        period=lambda data: data.month_label + " · " + data.hour_label,
        negative_share_pct_change=calendar.negative_share_change_pp,
        mean_residual_gw_change=calendar.mean_residual_change_gw,
    )
    for year, side in zip(YEARS, ("earlier", "later"), strict=True):
        counts, negative = rows[f"priced_hours_{year}"], rows[f"negative_hours_{year}"]
        rows[f"priced_{side}"] = negative.astype(str) + "/" + counts.astype(str)
        rows[f"negative_share_pct_{side}"] = 100 * negative / counts
        rows[f"mean_residual_gw_{side}"] = rows[f"mean_residual_gw_{year}"]
    calendar_chart(rows, "Month × hour", metric, field, unit, YEARS, show_chart)
    largest = rows.loc[rows[change].abs().idxmax()]
    if abs(largest[change]) >= 0.005:
        st.caption(f"Largest change at {largest.period}: {largest[change]:+.2f} {unit}. "
                   f"Negative / priced hours were {largest.priced_earlier} in 2026 and {largest.priced_later} in 2027.")
    else:
        st.caption("Changes were below 0.005 in every cell.")
    with st.expander("Heatmap values"):
        columns = {
            "period": "Delivery period",
            "priced_earlier": "2026 negative / priced h",
            "priced_later": "2027 negative / priced h",
            f"{field}_earlier": "2026",
            f"{field}_later": "2027",
            change: f"Change ({unit})",
        }
        st.dataframe(rows[list(columns)].rename(columns=columns).round(2), hide_index=True, width="stretch")


def render_quarterly_updates(show_chart):
    st.header("Quarterly updates")
    try:
        available = releases()
        if not available:
            st.info("No quarterly release is available. See the quarterly build command in the release guide.")
            return
        root = (st.selectbox("Quarter release", list(available), format_func=lambda path: label(path, available[path]))
                if len(available) > 1 else next(iter(available)))
        manifest = available[root]
        summary, daily, calendar = quarter_data(root, manifest)
    except (OSError, KeyError, ValueError) as error:
        st.error(f"Could not load the quarterly release. {error}")
        return

    quarter = manifest["quarter"]
    st.subheader(f"Q{quarter} 2027 vs Q{quarter} 2026")
    if manifest["data_status"] == "synthetic":
        st.info("Synthetic demonstration. Prices, generation, demand and irradiance are simulated.")
    st.caption(f"{period(manifest, 'baseline_')} vs {period(manifest, '')} · Europe/Berlin · Hourly prices")
    summary_table(summary)

    colors = alt.Color("Year:N", scale=alt.Scale(domain=[str(year) for year in YEARS], range=["#416E91", "#09766A"]))
    negative, profile = st.columns([1, 1.65])
    with negative:
        st.subheader("Negative prices by month")
        monthly_prices(calendar, colors, show_chart)
    with profile:
        st.subheader("Forchheim irradiance and German residual load")
        daily_weather_and_load(daily, colors, show_chart)
    st.caption("Prices apply to the Germany–Luxembourg zone. Forchheim irradiance describes one site. "
               "German residual load is grid demand minus PV and onshore and offshore wind.")
    heatmap(calendar, show_chart)
