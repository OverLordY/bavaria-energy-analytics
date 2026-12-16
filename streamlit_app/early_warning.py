"""Show the synthetic replay and its frozen pre-auction alert rules."""

import hashlib
import json

import altair as alt
import pandas as pd
import streamlit as st

METHODS = {"calendar": "Month × hour", "residual": "Forecast residual load"}
MODES = {"conservative": "Conservative", "balanced": "Balanced", "sensitive": "High sensitivity"}
SUMMARY = "early_warning_summary.json"
HOURS = "early_warning_hours.csv.gz"


@st.cache_data(show_spinner=False)
def read_replay(summary_path, hours_path, versions):
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    with hours_path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    if summary["data_status"] != "synthetic" or summary["hours_sha256"] != digest:
        raise ValueError("The hourly output does not match the synthetic replay manifest.")
    hours = pd.read_csv(hours_path)
    if len(hours) != 8760 or len(hours) != summary["test_hours"] or int(hours.negative.sum()) != summary["test_negative_hours"]:
        raise ValueError("The replay output does not match its coverage summary.")
    return summary, hours


def error_groups(hours, flag, dimension):
    import calendar
    time = pd.to_datetime(hours.delivery_local, utc=True).dt.tz_convert("Europe/Berlin")
    keys, names = {
        "Month": (time.dt.month - 1, list(calendar.month_abbr)[1:]),
        "Hour": (time.dt.hour, [f"{i:02}:00" for i in range(24)]),
        "Weekday": (time.dt.day_of_week, list(calendar.day_name)),
    }[dimension]
    alert, negative = hours[flag], hours.negative
    rows = pd.DataFrame({
        "Hours": 1, "Negative": negative, "Alerts": alert, "Correct alerts": alert & negative,
        "False alerts": alert & ~negative, "Missed": ~alert & negative,
        "Expected": hours.probability,
    }).groupby(keys).sum().reset_index(drop=True)
    rows.insert(0, dimension, names)
    rows["False / alerts"] = rows["False alerts"] / rows.Alerts.where(rows.Alerts > 0)
    rows["Missed / negative"] = rows.Missed / rows.Negative.where(rows.Negative > 0)
    rows["Mean forecast"] = rows.pop("Expected") / rows.Hours
    rows["Observed"] = rows.Negative / rows.Hours
    return rows


def show_errors(hours, flag, choice, show_chart):
    st.subheader(f"Where did {choice} make mistakes?")
    dimension = st.radio("Group all 2025 hours by", ["Month", "Hour", "Weekday"],
                         horizontal=True, key="warning_group")
    rows = error_groups(hours, flag, dimension)
    fields = ["False alerts", "Missed"]
    for field in fields:
        peak = rows[field].max()
        names = ", ".join(rows.loc[rows[field].eq(peak), dimension])
        st.write(f"Peak count · {field.lower()} · **{names}** ({peak} each)" if ", " in names
                 else f"Peak count · {field.lower()} · **{names}** ({peak})")
    long = rows.melt(id_vars=[dimension, "Hours", "Negative", "Alerts"], value_vars=fields,
                     var_name="Error", value_name="Count")
    chart = alt.Chart(long).mark_bar().encode(
        x=alt.X(f"{dimension}:N", sort=rows[dimension].tolist(), title="Berlin delivery time",
                axis=alt.Axis(labelAngle=-45 if dimension == "Hour" else 0)),
        xOffset=alt.XOffset("Error:N", sort=fields),
        y=alt.Y("Count:Q", title="Delivery hours"),
        color=alt.Color("Error:N", scale=alt.Scale(domain=fields, range=["#C45100", "#813BB5"])),
        tooltip=[f"{dimension}:N", "Error:N", "Count:Q", "Hours:Q", "Negative:Q", "Alerts:Q"])
    show_chart(chart, height=210)
    view = rows.copy()
    for col in view.columns[-4:]:
        view[col] = view[col].map(lambda v: "—" if pd.isna(v) else f"{v:.1%}")
    st.dataframe(view, hide_index=True, width="stretch")
    st.caption("False alerts are divided by alerts. Misses are divided by negative hours. "
               "A dash means the denominator is zero. Mean forecast and observed frequency use all "
               "hours in the group. Repeated autumn hours count separately.")
    st.download_button("Download grouped errors (CSV)", rows.to_csv(index=False),
                       file_name=f"warning_synthetic_2025_{flag}_{dimension}.csv", mime="text/csv")


def show_calibration(hours, calibration, show_chart):
    st.subheader("Probability calibration · 2025")
    st.caption("One forecast for all three modes. Platt scaling was fitted on 2024 logits. "
               "The alert thresholds were transformed with the same increasing function, preserving all decisions.")
    raw, fitted = calibration["raw"], calibration["calibrated"]
    st.write(f"Average forecast **{raw['mean']:.2%} → {fitted['mean']:.2%}** · "
             f"Synthetic negative-price frequency **{hours.negative.mean():.2%}**")
    st.dataframe(pd.DataFrame([{
        "Estimate": label, "Brier score": round(item["brier"], 5),
        "Log loss": round(item["log_loss"], 5), "Calibration error (pp)": round(100 * item["ece"], 3)
    } for label, item in (("Raw", raw), ("Calibrated", fitted))]), hide_index=True, width="stretch")
    st.caption("Lower is better for all three metrics. Calibration error is the weighted mean absolute "
               "gap between predicted and observed frequencies across ten equal-width bands.")
    bands = []
    for label, field in (("Raw", "logistic_score"), ("Calibrated", "probability")):
        group = (hours[field] * 10).astype(int).clip(upper=9)
        frame = hours.groupby(group).agg(Forecast=(field, "mean"), Observed=("negative", "mean"),
                                         Hours=("negative", "size"), Negative=("negative", "sum"))
        frame["Band"] = [f"{n*10}–{n*10+10}%" for n in frame.index]
        frame["Estimate"] = label
        bands.append(frame)
    data = pd.concat(bands, ignore_index=True)
    diagonal = alt.Chart(pd.DataFrame({"p": [0., 1.]})).mark_line(
        strokeDash=[5, 4], color="#788793").encode(x="p:Q", y="p:Q")
    points = alt.Chart(data).mark_point(filled=True, size=75).encode(
        x=alt.X("Forecast:Q", title="Mean forecast", axis=alt.Axis(format=".0%")),
        y=alt.Y("Observed:Q", title="Observed frequency", axis=alt.Axis(format=".0%")),
        color=alt.Color("Estimate:N", scale=alt.Scale(domain=["Raw", "Calibrated"],
                                                    range=["#425E98", "#007566"])),
        tooltip=["Estimate:N", "Band:N", "Hours:Q", "Negative:Q",
                 alt.Tooltip("Forecast:Q", format=".2%"), alt.Tooltip("Observed:Q", format=".2%")])
    show_chart(points + diagonal, height=285)
    st.caption("Above the diagonal, the model underestimated risk. Inspect the counts before interpreting "
               "small samples. Bands include their lower endpoint. Empty bands are omitted.")
    for col in ("Forecast", "Observed"):
        data[col] = data[col].map(lambda value: f"{value:.2%}")
    st.dataframe(data[["Estimate", "Band", "Hours", "Negative", "Forecast", "Observed"]],
                 hide_index=True, width="stretch")


def render_early_warning(release, show_chart):
    page = st.radio("Early warning", ["4.0 · 2026 validation", "4.0 · Weather & generation", "3.0 · Model comparison", "2.0 · Calibrated replay"],
                    horizontal=True, key="warning_version")
    if page.endswith("2026 validation"):
        from warning_holdout_view import render
        render(release.path("early-warning", SUMMARY).parent, show_chart)
        return
    if page.startswith("4.0"):
        from warning_v4 import render_weather
        render_weather(release.path("early-warning", SUMMARY).parent, show_chart)
        return
    if page.startswith("3.0"):
        from warning_v3 import render_models
        render_models(release.path("early-warning", SUMMARY).parent, show_chart)
        return
    st.header("Negative-price early warning 2.0")
    st.info("Synthetic 2025 replay · hourly DE–LU day-ahead prices · not a live alert feed")
    st.markdown("The synthetic price pattern follows calendar rules. For results on actual SMARD data, "
                "see the [2025 backtest](https://github.com/OverLordY/bavaria-energy-analytics"
                "#negative-price-early-warning).")
    summary_path, hours_path = (release.path("early-warning", name) for name in (SUMMARY, HOURS))
    try:
        summary, hours = read_replay(summary_path, hours_path, tuple(
            (stat.st_mtime_ns, stat.st_size) for stat in (summary_path.stat(), hours_path.stat())
        ))
    except (OSError, KeyError, ValueError) as error:
        st.error(f"The synthetic early-warning output could not be verified. {error}")
        return

    comparison = summary["comparison"]
    if "calibration" not in summary.get("logistic", {}):
        st.warning("The synthetic replay needs calibrated data.")
        return
    residual = comparison["residual"]
    choice = st.radio("Logistic regression · alert mode", list(MODES.values()), index=2,
                      horizontal=True, key="warning_mode")
    mode = next(k for k, label in MODES.items() if label == choice)
    stats = comparison[mode]
    flag = mode + "_alert"
    st.caption("Conservative prioritises precision. Balanced gives equal weight to precision and recall. "
               "High sensitivity prioritises finding more negative hours.")
    cols = st.columns(3)
    for col, field, title in zip(cols, ["true_alerts", "false_alerts", "missed"],
                                 ["Correct alerts", "False alerts", "Missed negative hours"]):
        col.metric(title, f"{stats[field]:,}", delta=f"{stats[field] - residual[field]:+,} vs residual rule",
                   delta_color="normal" if field == "true_alerts" else "inverse", border=True)
    st.write(f"**{choice}** caught **{stats['recall']:.1%}** of {summary['test_negative_hours']} negative "
             f"hours. **{stats['precision']:.1%}** of its {stats['alerts']:,} alerts were correct.")
    st.subheader("Annual comparison · 8,760 delivery hours")
    table = pd.DataFrame([{
        "Rule": label,
        "Alerts": stats["alerts"],
        "Correct alerts": stats["true_alerts"],
        "False alerts": stats["false_alerts"],
        "Missed negative hours": stats["missed"],
        "Precision": f"{stats['precision']:.1%}",
        "Recall": f"{stats['recall']:.1%}",
        "F1": f"{stats['f1']:.3f}",
        "Average precision": f"{stats['average_precision']:.3f}",
    } for key, label in {**METHODS, **MODES}.items() for stats in (comparison[key],)])
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption("Precision is the share of alerts that were correct. Recall is the share of negative-price "
               "hours caught. Average precision compares the rankings across thresholds.")
    replay, errors, calibration = st.tabs(["Hourly replay", "Error analysis", "Probability calibration"])
    with errors:
        show_errors(hours, flag, choice, show_chart)
    with calibration:
        show_calibration(hours, summary["logistic"]["calibration"], show_chart)
    with replay:
        show_day(hours, stats, flag, choice, summary, show_chart)


def show_day(hours, stats, flag, choice, summary, show_chart):
    residual = summary["comparison"]["residual"]
    st.subheader("Hourly replay")
    defaults = hours.loc[hours.negative & hours.conservative_alert, "delivery_date"]
    dates = hours.delivery_date.drop_duplicates().tolist()
    selected = st.selectbox("Delivery date (Europe/Berlin)", dates,
                            index=dates.index(defaults.iloc[0]) if not defaults.empty else 0,
                            key="early_warning_date")
    day = hours.loc[hours.delivery_date.eq(selected)].copy()
    day["delivery_hour"] = day.delivery_local.map(lambda value: value[11:16] + " UTC" + value[-6:])
    day["outcome"] = "Correct silence"
    day.loc[day[flag], "outcome"] = "False alert"
    day.loc[day.negative, "outcome"] = "Missed"
    day.loc[day.negative & day[flag], "outcome"] = "Correct alert"
    cutoff = stats["probability_threshold"]
    base = alt.Chart(day).encode(
        x=alt.X("delivery_hour:O", sort=day.delivery_hour.tolist(), title="Berlin delivery hour",
                axis=alt.Axis(labelAngle=-45, labelFontSize=10)),
        y=alt.Y("probability:Q", title="Negative-price probability", axis=alt.Axis(format=".0%"), scale=alt.Scale(domain=[0, 1])),
        tooltip=[alt.Tooltip("delivery_hour:N", title="Delivery hour"),
                 alt.Tooltip("probability:Q", title="Probability", format=".2%"),
                 alt.Tooltip("price_eur_mwh:Q", title="Synthetic €/MWh", format=".2f"),
                 alt.Tooltip("outcome:N", title=choice)],
    )
    dots = base.mark_point(filled=True, size=82).encode(color=alt.Color(
        "outcome:N", title="Outcome", scale=alt.Scale(
            domain=["Correct alert", "False alert", "Missed", "Correct silence"],
            range=["#007566", "#C45100", "#813BB5", "#77879B"])))
    rule = alt.Chart(pd.DataFrame({"cutoff": [cutoff]})).mark_rule(
        strokeDash=[6, 4], color="#AC4600").encode(y="cutoff:Q")
    show_chart(base.mark_line(color="#425E76") + rule + dots, height=260)
    st.caption(f"{choice} alerts at or above the dashed line ({cutoff:.2%}, rounded). "
               "Probabilities are calibrated on 2024. Prices and outcomes are shown after delivery.")
    fields = {
        "delivery_hour": "Delivery hour", "price_eur_mwh": "Synthetic €/MWh",
        "probability": "Probability", flag: choice, "outcome": "Outcome",
        "calendar_alert": "Calendar alert", "residual_alert": "Residual alert",
        "forecast_residual_gw": "Forecast residual GW",
    }
    daily = day[list(fields)].rename(columns=fields).round(4)
    daily["Probability"] = day.probability.map(lambda p: f"{p:.2%}")
    st.dataframe(daily, hide_index=True, width="stretch")
    with st.expander("Original residual-load forecast"):
        st.caption(f"Annual mean absolute error {summary['residual_mae_gw']:.2f} GW")
        forecast_limit = -residual["threshold"]
        base = alt.Chart(day).encode(
            x=alt.X("delivery_hour:O", title="Delivery hour (local time and UTC offset)",
                    sort=day.delivery_hour.tolist()),
            y=alt.Y("forecast_residual_gw:Q", title="Forecast residual load (GW)", scale=alt.Scale(zero=False)),
            tooltip=[
                alt.Tooltip("delivery_hour", title="Delivery hour"),
                alt.Tooltip("forecast_residual_gw", title="Forecast residual load (GW)", format=".2f"),
                alt.Tooltip("price_eur_mwh", title="Simulated day-ahead price (€/MWh)", format=".2f"),
                alt.Tooltip("negative", title="Simulated negative price"),
            ],
        )
        line = base.mark_line(color="#2E6159")
        points = base.mark_point(filled=True, size=62).encode(
            color=alt.Color("residual_alert:N", title="Residual rule alert",
                            scale=alt.Scale(domain=[False, True], range=["#2E6159", "#A34A27"]))
        )
        limit = alt.Chart(pd.DataFrame({"threshold_gw": [forecast_limit]})).mark_rule(
            color="#A34A27", strokeDash=[5, 4]
        ).encode(y="threshold_gw:Q")
        show_chart(line + points + limit, height=255)
        st.caption(f"Dashed line: {forecast_limit:.2f} GW alert threshold. "
                   f"Decision cutoff: {summary['decision_cutoff_local']}. "
                   "Simulated prices are displayed after the event.")
    with st.expander("Methods and timing"):
        st.write(
            "At 10:00 Berlin time on the previous day, logistic regression uses delivery hour, weekend "
            "and Sunday flags, seasonality, residual load 48 and 168 hours earlier, and day-ahead prices "
            "for the previous local day at the same hour and 168 hours earlier. The previous day's prices "
            "are assumed available from the earlier auction. Repeated local hours are averaged and a missing "
            "hour falls back to the weekly price. Prices are clipped to −50 through 150 €/MWh."
        )
        st.write(
            "Training and scaling use 2022–2023. The 2024 thresholds maximise F0.5, F1 and F2 respectively. "
            "The same model supplies the score for all three modes. We compared variants on 2025, so the results are "
            "exploratory. The replay excludes 2026."
        )
        st.write(
            "The calendar score is the synthetic negative-price rate by Berlin month and hour. "
            "The alternative forecasts German load minus PV and onshore/offshore wind using residual "
            "observations 48 and 168 UTC hours before delivery. Both models are fitted on 2022–2023. "
            "Their F1 thresholds are set independently on 2024 and evaluated on the same 2025 hours."
        )
        st.write(
            "The replay checks that lagged observations end before the decision cutoff, with an extra hour "
            "for publication. SMARD exports retain no as-published revision history for those observations. "
            "The demo simulates publication timing and does not use archived TSO forecasts. "
            "From 1 October 2025, the hourly target uses the mean of four quarter-hour prices."
        )
        st.markdown("[SMARD methodology and forecast publication timing]"
                    "(https://www.smard.de/page/home/wiki-article/522/206258/prognosedaten)")
    st.download_button("Download 2025 replay (CSV)", hours.to_csv(index=False),
                       file_name="negative_price_warning_2025_synthetic.csv", mime="text/csv")
