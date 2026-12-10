"""Show the historical monthly aggregates in the public demo."""

import json
import os
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from data import PROJECT

PUBLISHED = PROJECT / "data/demo/observed/2026-vs-2025/monthly_summary.json"
LOCAL = PROJECT / "data/local/powerbi-annual/2026-vs-2025/observed_month_comparison.json"


def render_observed_months(show_chart):
    try:
        configured = os.environ.get("BAVARIA_OBSERVED_SNAPSHOT")
        path = Path(configured) if configured else LOCAL if LOCAL.is_file() else PUBLISHED
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        if snapshot["data_status"] != "historical":
            raise ValueError("Expected historical prices.")
        rows = pd.DataFrame(snapshot["rows"]).sort_values("month_order")
    except (OSError, KeyError, ValueError):
        st.warning("The observed SMARD comparison could not be loaded.")
        return

    period = "January–December" if len(rows) == 12 else "January–November"
    st.subheader(f"Observed SMARD prices · {period}")
    st.caption("Germany–Luxembourg day-ahead · matched delivery months in 2025 and 2026 · Europe/Berlin")
    chart = rows.melt(id_vars=["month"], value_vars=["negative_2025", "negative_2026"],
                      var_name="year", value_name="negative_hours")
    chart["year"] = chart["year"].str[-4:]
    show_chart(alt.Chart(chart).mark_bar(cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
        x=alt.X("month:N", sort=rows["month"].tolist(), title=None),
        xOffset=alt.XOffset("year:N"),
        y=alt.Y("negative_hours:Q", title="Negative-price hours", axis=alt.Axis(tickMinStep=1)),
        color=alt.Color("year:N", title="Delivery year",
                        scale=alt.Scale(domain=["2025", "2026"], range=["#416E91", "#09766A"])),
        tooltip=[alt.Tooltip("month:N", title="Delivery month"), alt.Tooltip("year:N", title="Year"),
                 alt.Tooltip("negative_hours:Q", title="Negative-price hours", format=".0f")],
    ), 245)
    st.caption("A zero-height bar represents zero negative-price hours. Coverage is shown below.")
    columns = {
        "month": "Month",
        "expected_hours": "Expected h per year",
        "direct_2025": "Direct SMARD h 2025",
        "negative_2025": "Negative h 2025",
        "direct_2026": "Direct SMARD h 2026",
        "recovered_2026": "Recovered h 2026",
        "verified_2026": "Verified h 2026",
        "negative_2026": "Negative h 2026",
        "negative_delta": "Δ negative h",
    }
    st.dataframe(rows[list(columns)].rename(columns=columns), hide_index=True, row_height=30, height=50 + 30 * len(rows))
    st.info("**21 November 2026 · 24 hours recovered.** " + snapshot["recovery_note"])
    st.caption("After 1 October 2025, hourly prices are the mean of four quarters. "
               "[Bundesnetzagentur | SMARD.de](https://www.smard.de/en/downloadcenter/download-market-data/) · "
               "[Fraunhofer Energy-Charts](https://api.energy-charts.info/)")
    st.divider()
