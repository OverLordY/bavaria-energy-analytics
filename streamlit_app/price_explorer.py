"""Explore the day-ahead price series and compare two household PV choices."""

from calendar import monthrange
from datetime import timedelta

import altair as alt
import pandas as pd
import streamlit as st

from price_drivers import MANIFEST as DRIVER_MANIFEST, MODULE as DRIVER_MODULE, render_price_drivers
from solar_weather import WEATHER_FILE, WEATHER_MANIFEST, render_solar_overlap

BERLIN = "Europe/Berlin"
PRICE_FILE = "day_ahead_intervals.csv"
DAYS_PER_WEEK = 7
PALETTE = {"Low": "#167D6E", "Middle": "#C79A24", "High": "#BB4C45"}
NEGATIVE = "#7947A8"
PRICE = "price_eur_mwh"
PRICE_TITLE = "Day-ahead price (ct/kWh)"


def window(rows, first_day, days, minutes):
    start = pd.Timestamp(first_day, tz=BERLIN).tz_convert("UTC")
    end = pd.Timestamp(first_day + timedelta(days=days), tz=BERLIN).tz_convert("UTC")
    expected = pd.date_range(start, end, freq=f"{minutes}min", inclusive="left", name="start_utc")
    result = rows.set_index("start_utc").reindex(expected).reset_index()
    local = result.start_utc.dt.tz_convert(BERLIN)
    result["delivery_date"] = local.dt.date
    result["delivery_hour"] = local.dt.hour
    wall_clock = local.dt.strftime("%H:%M")
    result["slot"] = wall_clock
    if days == 1:
        repeated = wall_clock.duplicated(keep=False)
        result["slot"] = wall_clock + local.dt.strftime(" %Z").where(repeated, "")
    result["delivery_time"] = local.dt.strftime("%Y-%m-%d %H:%M %Z")
    result["price_ct_kwh"] = result[PRICE] / 10
    return result


def price_bands(values):
    low, high = values.quantile([.25, .75])
    bands = pd.Series("Middle", index=values.index)
    if low < high:
        bands.loc[values <= low] = "Low"
        bands.loc[values >= high] = "High"
    else:
        bands.loc[values < low] = "Low"
        bands.loc[values > high] = "High"
    return bands


def day_chart(rows, minutes):
    plotted = rows.assign(band=price_bands(rows.price_ct_kwh))
    slots = plotted.slot.tolist()
    ticks = slots[::max(1, 180 // minutes)]
    x = alt.X("slot:N", scale=alt.Scale(domain=slots),
              axis=alt.Axis(values=ticks, title="Delivery time (Europe/Berlin)", labelAngle=0))
    y = alt.Y("price_ct_kwh:Q", title=PRICE_TITLE, scale=alt.Scale(zero=True))
    tooltip = [
        alt.Tooltip("delivery_time:N", title="Delivery start"),
        alt.Tooltip("price_ct_kwh:Q", title="ct/kWh", format=".2f"),
        alt.Tooltip(f"{PRICE}:Q", title="€/MWh", format=".2f"),
        alt.Tooltip("band:N", title="Within-day price band"),
        alt.Tooltip("price_basis:N", title="Series"),
    ]
    priced = alt.Chart(plotted.dropna(subset=[PRICE])).encode(x=x, y=y, tooltip=tooltip)
    bars = priced.mark_bar().encode(color=alt.Color("band:N", title="Price band",
        scale=alt.Scale(domain=list(PALETTE), range=list(PALETTE.values()))))
    negatives = priced.transform_filter(alt.datum.price_ct_kwh < 0).mark_point(
        color=NEGATIVE, filled=True, shape="triangle-down", size=65, opacity=1)
    zero_prices = priced.transform_filter(alt.datum.price_ct_kwh == 0).mark_tick(color=PALETTE["Middle"], thickness=2)
    zero = alt.Chart(pd.DataFrame({"zero": [0]})).mark_rule(color="#657975").encode(y="zero:Q")
    return bars + zero + negatives + zero_prices


def week_summary(rows, minutes):
    groups = rows.groupby("delivery_date").price_ct_kwh
    result = groups.agg(low="min", high="max", mean="mean", priced="count", expected="size")
    result["p25"] = groups.quantile(.25)
    result["p75"] = groups.quantile(.75)
    result["negative_hours"] = rows.price_ct_kwh.lt(0).groupby(rows.delivery_date).sum() * (minutes / 60)
    result = result.reset_index()
    days = pd.to_datetime(result.delivery_date)
    result["date_key"] = days.dt.strftime("%Y-%m-%d")
    result["label"] = days.dt.strftime("%a %d %b")
    return result


def week_chart(rows):
    x = alt.X("label:N", scale=alt.Scale(domain=rows.label.tolist()), axis=alt.Axis(title=None, labelAngle=0))
    tooltip = [alt.Tooltip("date_key:N", title="Delivery day")]
    tooltip.extend(alt.Tooltip(f"{field}:Q", title=title, format=".2f") for field, title in (
        ("low", "Min · ct/kWh"), ("p25", "P25 · ct/kWh"), ("mean", "Mean · ct/kWh"),
        ("p75", "P75 · ct/kWh"), ("high", "Max · ct/kWh"), ("negative_hours", "Negative hours"),
    ))
    base = alt.Chart(rows.dropna(subset=["mean"])).encode(x=x, tooltip=tooltip)

    def range_mark(chart, color, size, low, high):
        return chart.mark_rule(color=color, size=size).encode(
            y=alt.Y(f"{low}:Q", title=PRICE_TITLE, scale=alt.Scale(zero=True)), y2=f"{high}:Q")

    full = range_mark(base, "#70827E", 2, "low", "high")
    bottom = range_mark(base.transform_filter(alt.datum.low < alt.datum.p25), PALETTE["Low"], 9, "low", "p25")
    top = range_mark(base.transform_filter(alt.datum.p75 < alt.datum.high), PALETTE["High"], 9, "p75", "high")
    negatives = base.transform_filter(alt.datum.negative_hours > 0).mark_point(
        color=NEGATIVE, filled=True, shape="triangle-down", size=65, opacity=1).encode(y="low:Q")
    mean = base.mark_point(color="#206A98", filled=True, shape="diamond", size=95, opacity=1).encode(y="mean:Q")
    zero = alt.Chart(pd.DataFrame({"zero": [0]})).mark_rule(color="#657975").encode(y="zero:Q")
    return zero + full + bottom + top + negatives + mean


def heatmap_cells(rows, minutes):
    hours = rows.assign(negative=rows[PRICE].lt(0)).groupby(["delivery_date", "delivery_hour"])
    cells = hours.agg(expected=(PRICE, "size"), priced=(PRICE, "count"),
                     negative=("negative", "sum"), min_price=("price_ct_kwh", "min"))
    grid = pd.MultiIndex.from_product([rows.delivery_date.unique(), range(24)], names=cells.index.names)
    cells = cells.reindex(grid).reset_index()
    cells["negative_pct"] = cells.negative / cells.priced.where(cells.priced > 0) * 100
    cells["expected_minutes"] = cells.expected.fillna(0) * minutes
    cells["priced_minutes"] = cells.priced.fillna(0) * minutes
    cells["negative_minutes"] = cells.negative.where(cells.priced > 0) * minutes
    cells["status"] = "Priced"
    cells.loc[cells.priced_minutes < cells.expected_minutes, "status"] = "Incomplete coverage"
    cells.loc[cells.priced_minutes.eq(0), "status"] = "Missing price"
    cells.loc[cells.expected_minutes.eq(0), "status"] = "Skipped by clock change"
    cells["date_label"] = pd.to_datetime(cells.delivery_date).dt.strftime("%d %b")
    cells["hour_label"] = cells.delivery_hour.map(lambda hour: f"{hour:02d}:00")
    return cells


def heatmap_chart(cells):
    hours = list(cells.hour_label.unique())
    base = alt.Chart(cells).encode(
        x=alt.X("hour_label:N", scale=alt.Scale(domain=hours),
                axis=alt.Axis(title="Hour of delivery (Europe/Berlin)", labelAngle=0, values=hours[::3])),
        y=alt.Y("date_label:N", sort=list(cells.date_label.unique()), title="Delivery day"),
        tooltip=[
            alt.Tooltip("date_label:N", title="Delivery day"), alt.Tooltip("hour_label:N", title="Local hour"),
            alt.Tooltip("status:N", title="Coverage"),
            alt.Tooltip("expected_minutes:Q", title="Expected minutes"),
            alt.Tooltip("priced_minutes:Q", title="Priced minutes"),
            alt.Tooltip("negative_minutes:Q", title="Negative minutes"),
            alt.Tooltip("min_price:Q", title="Minimum price (ct/kWh)", format=".5~f"),
        ],
    )
    blank = base.transform_filter(alt.datum.priced_minutes == 0).mark_rect(
        stroke="#FFFFFF", strokeWidth=0.6).encode(
            color=alt.condition(alt.datum.expected_minutes == 0, alt.value("#EDF0F1"), alt.value("#A1ADB0")))
    priced = base.transform_filter(alt.datum.priced_minutes > 0).mark_rect(
        stroke="#FFFFFF", strokeWidth=0.6).encode(
            color=alt.Color("negative_pct:Q", title="Negative share (%)",
                            scale=alt.Scale(domain=[0, 100], range=["#EFE9F8", "#572782"])))
    return blank + priced


def negative_price_comparison(series, minutes):
    local = series.start_utc.dt.tz_convert(BERLIN)
    latest = local.dt.year.max()
    month_day = local.dt.month * 100 + local.dt.day
    dates = [month_day[local.dt.year == year] for year in (latest - 1, latest)]
    if any(values.empty for values in dates):
        return []
    lower, upper = max(values.min() for values in dates), min(values.max() for values in dates)
    if lower > upper:
        return []
    results = []
    for year in (latest - 1, latest):
        selected = (local.dt.year == year) & month_day.between(lower, upper)
        priced = series[PRICE].notna() & selected
        negative = series[PRICE].lt(0) & priced
        midday = local.dt.hour.between(12, 17) & priced
        results.append({
            "period": f"{local[selected].min():%d %b} – {local[selected].max():%d %b %Y}",
            "priced_hours": priced.sum() * minutes / 60,
            "negative_hours": negative.sum() * minutes / 60,
            "negative_days": local[negative].dt.date.nunique(),
            "negative_pct": negative.sum() / priced.sum() * 100 if priced.any() else None,
            "midday_pct": (negative & midday).sum() / midday.sum() * 100 if midday.any() else None,
        })
    return results


def show_price_comparison(series, minutes):
    windows = negative_price_comparison(series, minutes)
    if not windows:
        return
    st.subheader("Negative prices in matching periods")
    display = pd.DataFrame(windows).rename(columns={
        "period": "Delivery dates", "priced_hours": "Priced hours", "negative_hours": "Negative hours",
        "negative_days": "Days with negative prices", "negative_pct": "Negative share (%)",
        "midday_pct": "Negative share 12:00–18:00 (%)",
    })
    st.dataframe(display.round(2), hide_index=True, width="stretch")
    before, after = [item["negative_pct"] for item in windows]
    if before is not None and after is not None:
        st.caption(f"Change in negative share: {after - before:+.2f} percentage points. "
                   "Shares use priced delivery time at the selected resolution. Midday uses local time.")


def household_values(surplus, efficiency, export_rate, import_rate):
    delivered = surplus * efficiency / 100
    export_now = surplus * export_rate / 100
    avoid_import = delivered * import_rate / 100
    return delivered, export_now, avoid_import, avoid_import - export_now


def household_example(metrics):
    st.subheader("Forchheim household PV example")
    st.caption("Neunkirchen am Brand · Landkreis Forchheim. Enter illustrative rates or the rates from your contract.")
    left, right = st.columns(2)
    surplus = left.number_input("PV surplus available (kWh)", min_value=0., value=5., step=.5, key="pv_surplus")
    efficiency = right.number_input("Battery round-trip efficiency (%)", min_value=1., max_value=100.,
                                    value=90., step=1., key="pv_efficiency")
    export_rate = left.number_input("Effective export payment (ct/kWh)", value=8., step=1., key="pv_export")
    import_rate = right.number_input("Later import cost (ct/kWh)", value=30., step=1., key="pv_import")
    delivered, export_now, avoid_import, difference = household_values(surplus, efficiency, export_rate, import_rate)
    metrics([
        ("Export now", f"€{export_now:,.2f}"),
        ("Store and use later", f"€{avoid_import:,.2f}"),
        ("Value difference", f"{difference:+,.2f} €"),
    ])
    st.caption(f"The battery delivers {delivered:,.2f} kWh after losses. The example assumes an existing battery, "
               "enough spare capacity and later household demand for all delivered energy. Battery wear is outside "
               "this comparison. Export and import rates come from the inputs above.")
    st.markdown("[EEG remuneration (Bundesnetzagentur)](https://www.bundesnetzagentur.de/DE/Fachthemen/"
                "ElektrizitaetundGas/ErneuerbareEnergien/EEG_Foerderung/artikel.html) · "
                "[Negative-price rules (Clearingstelle EEG)](https://www.clearingstelle-eeg-kwkg.de/haeufige-rechtsfrage/264)")


@st.cache_data(show_spinner=False, max_entries=3)
def prepared_prices(release, file_version):
    prices = release.read("bi", PRICE_FILE)
    prices["start_utc"] = pd.to_datetime(prices.start_utc, utc=True)
    prices[PRICE] = pd.to_numeric(prices[PRICE])
    dates = prices.start_utc.dt.tz_convert(BERLIN).dt.date
    return prices, dates


def render_price_explorer(release, load, metrics, show_chart, metadata):
    st.header("Day & week prices")
    st.caption("Bavaria · Germany–Luxembourg (DE–LU) day-ahead market · Europe/Berlin")
    st.markdown("**All Bavarian districts share the same wholesale day-ahead price for each delivery interval.**")
    with st.expander("Installed capacity by district"):
        districts = load(release, "bi", "districts.csv")
        options = districts.set_index("kreis_ags").district_label.to_dict()
        geography = list(options)
        district = st.selectbox("Bavarian district or independent city", geography,
                                index=geography.index("09474") if "09474" in geography else 0,
                                format_func=options.__getitem__, key="price_district")
        capacity = load(release, "bi", "installed_capacity.csv")
        local = capacity.loc[capacity.kreis_ags == district].iloc[0]
        st.caption(f"Local installed capacity · {local.pv_gross_mwp:,.2f} MWp PV · "
                   f"{local.battery_usable_mwh:,.2f} MWh usable battery storage.")

    try:
        stat = release.path("bi", PRICE_FILE).stat()
        prices, dates = prepared_prices(release, (stat.st_size, stat.st_mtime_ns))
    except FileNotFoundError:
        st.info("Interval prices are unavailable in this shared release. Rebuild the BI export to enable the charts.")
        household_example(metrics)
        return
    synthetic = metadata.get("data_status") == "synthetic"
    cutoff_label = "Synthetic coverage through" if synthetic else "Data cutoff"
    st.caption(f"{cutoff_label}: {dates.max():%d %b %Y} (delivery date, Europe/Berlin).")
    recovery = metadata.get("price_explorer", {}).get("recovery")
    if recovery:
        st.caption(f"SMARD CSV gap: {', '.join(recovery['recovered_delivery_dates'])}. "
                   f"{recovery['recovered_native_intervals']} quarter-hours recovered from the same SMARD series "
                   f"via Fraunhofer Energy-Charts after matching {recovery['matching_overlapping_intervals']} "
                   "neighbouring intervals.")

    period_box, resolution_box, date_box = st.columns([1.9, 1.03, 1.06])
    views = ["Day", "Week", "Heatmap"]
    if all(
        release.path("weather", name).is_file() for name in (WEATHER_FILE, WEATHER_MANIFEST)
    ):
        views.append("Solar overlap")
    if release.path(DRIVER_MODULE, DRIVER_MANIFEST).is_file():
        views.append("Price drivers")
    period = period_box.radio("View", views, horizontal=True, key="price_period", bind="query-params")
    if period == "Price drivers":
        resolution_box.caption("Hourly generation, load and prices")
        render_price_drivers(release, show_chart, synthetic=synthetic)
        return
    if period == "Solar overlap":
        resolution_box.caption("Hourly weather and prices")
        render_solar_overlap(release, prices, date_box, show_chart, synthetic=synthetic)
        return
    resolution = resolution_box.radio("Price resolution", ["Hourly", "Native 15-minute"],
                                       horizontal=True, key="price_resolution")
    minutes = 60 if resolution == "Hourly" else 15
    series = prices.loc[prices.resolution_minutes == minutes]
    if series[PRICE].notna().sum() == 0:
        st.info(f"No priced intervals at the {minutes}-minute resolution in this release.")
        household_example(metrics)
        return

    available = dates.loc[series.index]
    first_available, last_available = available.min(), available.max()
    date_key = "price_date"
    if st.session_state.get(date_key) is None:
        st.session_state[date_key] = dates.max()
    date_label = {"Day": "Delivery date", "Week": "Date in the ISO week", "Heatmap": "Date in the month"}
    anchor = date_box.date_input(date_label[period],
                                 value=None, min_value=dates.min(),
                                 max_value=dates.max(), key=date_key)
    if anchor is None:
        return
    if period == "Heatmap":
        first, days = anchor.replace(day=1), monthrange(anchor.year, anchor.month)[1]
    elif period == "Week":
        first, days = anchor - timedelta(days=anchor.weekday()), DAYS_PER_WEEK
    else:
        first, days = anchor, 1
    rows = window(series, first, days, minutes)
    priced = rows[PRICE].notna()
    negative_hours = rows[PRICE].lt(0).sum() * minutes / 60
    priced_hours, expected_hours = priced.sum() * minutes / 60, len(rows) * minutes / 60
    average = rows.price_ct_kwh.mean()
    metrics([
        ("Mean day-ahead price", f"{average:,.2f} ct/kWh" if priced.any() else "—"),
        ("Negative-price time", f"{negative_hours:,.2f} h" if priced.any() else "—"),
        ("Priced delivery time", f"{priced_hours:g} / {expected_hours:g} h"),
    ])
    st.caption(f"Selected delivery dates {first:%d %b %Y} to {first + timedelta(days=days - 1):%d %b %Y}. "
               f"Available at this resolution {first_available:%d %b %Y} to {last_available:%d %b %Y}. "
               + ("Hourly display includes hourly comparisons after the market switch on 1 October 2025."
                  if minutes == 60 else "Native quarters start on 1 October 2025."))
    if not priced.all():
        st.warning("Some delivery intervals in this view have no price. Averages and negative time use priced intervals only.")
    if period == "Heatmap":
        show_chart(heatmap_chart(heatmap_cells(rows, minutes)), height=days * 14)
        st.caption("Purple shows the share of priced minutes below zero. Grey marks missing prices. "
                   "Light grey marks an hour skipped by the clock change. A repeated local hour includes both deliveries.")
    elif priced.any() and period == "Day":
        show_chart(day_chart(rows, minutes))
        st.caption("Green ≤ daily P25 · yellow middle · red ≥ daily P75 · purple triangles mark prices below zero. "
                   "Prices equal to a shared percentile boundary use the middle band.")
    elif priced.any():
        week = week_summary(rows, minutes)
        show_chart(week_chart(week))
        st.caption("Thin line min–max · green min–P25 · red P75–max · blue diamond time-weighted mean · "
                   "purple triangle marks a local day with a negative price.")
        viewed_day = st.selectbox("Day to inspect", week.loc[week.priced > 0, "delivery_date"].tolist(),
                                  format_func=lambda value: value.strftime("%A %d %B"), key="price_week_day")

        def open_day():
            st.session_state[date_key] = viewed_day
            st.session_state.price_period = "Day"

        st.button("Open this day", on_click=open_day, key="price_open_day")

    show_price_comparison(series, minutes)
    household_example(metrics)
