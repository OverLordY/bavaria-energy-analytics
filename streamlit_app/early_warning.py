"""Show the synthetic replay and its frozen pre-auction alert rules."""

import hashlib
import json

import altair as alt
import pandas as pd
import streamlit as st

METHODS = {"calendar": "Month × hour", "residual": "Forecast residual load"}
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


def render_early_warning(release, show_chart):
    st.header("Negative-price early warning")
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
    calendar, residual = (comparison[key] for key in METHODS)
    cols = st.columns(3)
    cols[0].metric("Test coverage", f"{summary['test_hours']:,} h", border=True)
    cols[1].metric("Synthetic negative-price hours", str(summary["test_negative_hours"]), border=True)
    cols[2].metric("Residual forecast MAE", f"{summary['residual_mae_gw']:.2f} GW", border=True)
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
    } for key, label in METHODS.items() for stats in (comparison[key],)])
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption("Precision is the share of alerts that were correct. Recall is the share of negative-price "
               "hours caught. Average precision compares the rankings across thresholds.")
    st.write(
        f"The residual forecast caught **{residual['true_alerts']} of {summary['test_negative_hours']}** "
        f"negative-price hours versus **{calendar['true_alerts']}** for month × hour. "
        f"False alerts were **{residual['false_alerts']:,}** versus **{calendar['false_alerts']:,}** "
        "at the thresholds fixed before testing."
    )

    defaults = hours.loc[hours.negative & hours.residual_alert, "delivery_date"]
    dates = hours.delivery_date.drop_duplicates().tolist()
    selected = st.selectbox("Delivery date (Europe/Berlin)", dates,
                            index=dates.index(defaults.iloc[0]) if not defaults.empty else 0,
                            key="early_warning_date")
    day = hours.loc[hours.delivery_date.eq(selected)].copy()
    day["delivery_hour"] = day.delivery_local.map(lambda value: value[11:16] + " UTC" + value[-6:])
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
    fields = {
        "delivery_hour": "Delivery hour", "price_eur_mwh": "Synthetic €/MWh",
        "forecast_residual_gw": "Forecast residual GW", "negative": "Negative price",
        "calendar_alert": "Calendar alert", "residual_alert": "Residual alert",
    }
    st.dataframe(day[list(fields)].rename(columns=fields).round(2), hide_index=True, width="stretch")

    with st.expander("Methods and timing"):
        st.write(
            "The calendar score is the synthetic negative-price rate by Berlin month and hour. "
            "The alternative forecasts German load minus PV and onshore/offshore wind using residual "
            "observations 48 and 168 UTC hours before delivery. Both models are fitted on 2022–2023. "
            "Their F1 thresholds are set independently on 2024 and evaluated on the same untouched 2025 hours."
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
