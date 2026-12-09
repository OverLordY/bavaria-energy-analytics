"""Compare comparable calendar slices within the historical price-driver release."""

from calendar import month_abbr, month_name

import altair as alt
import pandas as pd
import streamlit as st

BREAKDOWNS = {
    "Month × hour": ["delivery_month", "delivery_hour"],
    "Month": ["delivery_month"],
    "Hour of day": ["delivery_hour"],
}
METRICS = {
    "Negative-price share": ("negative_share_pct", "percentage points"),
    "Mean residual load": ("mean_residual_gw", "GW"),
}


def compare_by_time(hours, breakdown, clock, years):
    selected = hours.dropna(subset=["price_eur_mwh", "residual_load_gw"])
    if clock == "12:00–18:00":
        selected = selected.loc[selected.delivery_hour.between(12, 17)]
    selected = selected.assign(
        delivery_month=pd.to_datetime(selected.delivery_date).dt.month,
        negative=selected.price_eur_mwh.lt(0),
    )
    keys = BREAKDOWNS[breakdown]
    totals = selected.groupby(["delivery_year", *keys]).agg(
        hours=("negative", "size"),
        negatives=("negative", "sum"),
        mean_residual_gw=("residual_load_gw", "mean"),
    ).reset_index()
    totals["negative_share_pct"] = 100 * totals.negatives.div(totals.hours)

    earlier, later = [
        totals.loc[totals.delivery_year.eq(year)].drop(columns="delivery_year").set_index(keys)
        for year in years
    ]
    paired = earlier.add_suffix("_earlier").join(later.add_suffix("_later"), how="outer").reset_index()
    paired = paired.sort_values(keys).reset_index(drop=True)
    paired["negative_share_pct_change"] = paired.negative_share_pct_later - paired.negative_share_pct_earlier
    paired["mean_residual_gw_change"] = paired.mean_residual_gw_later - paired.mean_residual_gw_earlier
    paired["negatives_change"] = paired.negatives_later - paired.negatives_earlier
    if "delivery_month" in keys:
        paired["month_label"] = paired.delivery_month.map(dict(enumerate(month_abbr)))
    if "delivery_hour" in keys:
        paired["hour_label"] = paired.delivery_hour.map(lambda hour: f"{hour:02d}:00")
    if breakdown == "Month × hour":
        paired["period"] = paired.month_label + " · " + paired.hour_label
    elif breakdown == "Month":
        paired["period"] = paired.delivery_month.map(dict(enumerate(month_name)))
    else:
        paired["period"] = paired.hour_label
    return paired


def calendar_chart(rows, breakdown, metric, field, unit, years, show_chart):
    change = f"{field}_change"
    axis_unit = "pp" if unit == "percentage points" else unit
    title = f"{years[1]} − {years[0]} ({axis_unit})"
    tooltip = [
        alt.Tooltip("period:N", title="Delivery period"),
        alt.Tooltip(f"{change}:Q", title=title, format="+.2f"),
        alt.Tooltip(f"{field}_earlier:Q", title=f"{metric} · {years[0]}", format=".2f"),
        alt.Tooltip(f"{field}_later:Q", title=f"{metric} · {years[1]}", format=".2f"),
        alt.Tooltip("priced_earlier:N", title=f"Negative / priced hours · {years[0]}"),
        alt.Tooltip("priced_later:N", title=f"Negative / priced hours · {years[1]}"),
    ]
    base = alt.Chart(rows).encode(tooltip=tooltip)
    if breakdown == "Month × hour":
        maximum = float(rows[change].abs().max()) or 1.0
        hour_order = rows.hour_label.unique().tolist()
        hour_order.sort()
        chart = base.mark_rect(stroke="white", strokeWidth=0.5).encode(
            x=alt.X("hour_label:N", sort=hour_order,
                    axis=alt.Axis(title="Local hour (Europe/Berlin)", labelAngle=0, values=hour_order[::2])),
            y=alt.Y("month_label:N", sort=rows.month_label.unique().tolist(), title="Month"),
            color=alt.Color(f"{change}:Q", title=title,
                            scale=alt.Scale(domain=[-maximum, 0, maximum], range=["#196675", "#F2EEE6", "#A84925"])),
        )
        show_chart(chart, height=max(180, 25 * rows.month_label.nunique()))
    else:
        bars = base.mark_bar().encode(
            x=alt.X(f"{change}:Q", title=title, scale=alt.Scale(zero=True)),
            y=alt.Y("period:N", sort=rows.period.tolist(), title=None),
            color=alt.condition(alt.datum[change] < 0, alt.value("#196675"), alt.value("#A84925")),
        )
        show_chart(bars, height=max(170, 21 * len(rows)))


def render_time_comparison(hours, clock, years, show_chart):
    st.subheader("Monthly and hourly changes")
    earlier, later = years
    st.caption(f"Same calendar periods in {earlier} and {later} · Europe/Berlin · Delivery hours {clock}. "
               "The repeated autumn hour includes both deliveries.")
    view_box, metric_box = st.columns(2)
    breakdown = view_box.radio("Breakdown", list(BREAKDOWNS), horizontal=True, key="driver_calendar_breakdown")
    metric = metric_box.radio("Metric", list(METRICS), horizontal=True, key="driver_calendar_metric")
    field, unit = METRICS[metric]
    change = f"{field}_change"
    rows = compare_by_time(hours, breakdown, clock, years)
    paired = rows.dropna(subset=[change]).copy()
    if paired.empty:
        st.info("No periods have paired data in both years with these filters.")
        return
    for side in ("earlier", "later"):
        paired[f"priced_{side}"] = [
            f"{int(neg)}/{int(total)}"
            for neg, total in zip(paired[f"negatives_{side}"], paired[f"hours_{side}"], strict=True)
        ]
    largest = paired.loc[paired[change].abs().idxmax()]
    if field == "negative_share_pct":
        values = (f"{earlier} {largest.negative_share_pct_earlier:.2f}% ({largest.priced_earlier} h) · "
                  f"{later} {largest.negative_share_pct_later:.2f}% ({largest.priced_later} h)")
    else:
        values = (f"{earlier} {largest.mean_residual_gw_earlier:.2f} GW · "
                  f"{later} {largest.mean_residual_gw_later:.2f} GW")
    st.markdown(f"**{largest.period}** had the largest change ({largest[change]:+.2f} {unit}). {values}.")
    calendar_chart(paired, breakdown, metric, field, unit, years, show_chart)
    st.caption("Teal means a lower value in the later year. Orange means a higher value. "
               "Shares use the priced hours with residual-load data in each period.")

    with st.expander("Compare period values and counts"):
        fields = {
            "period": "Delivery period",
            "priced_earlier": f"{earlier} negative / priced h",
            "priced_later": f"{later} negative / priced h",
            "negatives_change": "Change in negative h",
            "negative_share_pct_earlier": f"{earlier} negative %",
            "negative_share_pct_later": f"{later} negative %",
            "negative_share_pct_change": "Change (percentage points)",
            "mean_residual_gw_earlier": f"{earlier} residual GW",
            "mean_residual_gw_later": f"{later} residual GW",
            "mean_residual_gw_change": "Change in residual GW",
        }
        sorted_rows = paired.loc[paired[change].abs().sort_values(ascending=False, kind="stable").index]
        st.dataframe(sorted_rows[list(fields)].rename(columns=fields).round(2), hide_index=True, width="stretch")
