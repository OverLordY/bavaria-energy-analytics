"""Public synthetic model comparison. Training dependencies are offline only."""
import hashlib
import json

import altair as alt
import pandas as pd
import streamlit as st

NAMES = {"lightgbm": "LightGBM", "forest": "Random Forest", "logit": "Logistic + calendar"}
POLICIES = {"fixed": "Same probability as 2.0", "f2": "Maximise F2 on 2024", "80": "Reach 80% recall on 2024"}


@st.cache_data(show_spinner=False)
def load_models(folder, revision):
    info = json.loads((folder / "warning_v3.json").read_text(encoding="utf-8"))
    path = folder / "warning_v3.csv.gz"
    if info["data_status"] != "synthetic" or info["year"] != 2025:
        raise ValueError("Unexpected release")
    if hashlib.sha256(path.read_bytes()).hexdigest() != info["hours_sha256"]:
        raise ValueError("Model data and manifest differ")
    hours = pd.read_csv(path, keep_default_na=False)
    if len(hours) != 8760 or hours.delivery_local.nunique() != 8760:
        raise ValueError("Missing or repeated delivery hours")
    return hours, info["comparison"]


def render_models(folder, show_chart):
    st.header("Negative-price early warning 3.0")
    st.info("Synthetic 2025 replay · 8,760 DE–LU hours · 51 negative hours · Berlin time")
    st.markdown("Price dips follow synthetic calendar rules. Model rankings differ from the "
                "[historical SMARD results](https://github.com/OverLordY/bavaria-energy-analytics"
                "#historical-model-comparison-for-2025).")
    try:
        h, stats = load_models(folder, tuple((folder / file).stat().st_mtime_ns
                                            for file in ("warning_v3.json", "warning_v3.csv.gz")))
    except (OSError, KeyError, ValueError) as exc:
        st.error(f"Cannot verify the model comparison. {exc}")
        return
    h_all = h
    base = stats["v2"]
    st.write("**Goal** · Detect at least 80% of negative hours with fewer than "
             f"{base['false_alerts']} false alerts. The reference is 2.0 High sensitivity.")
    option = st.radio("Threshold for 3.0 models", list(POLICIES.values()), horizontal=True, key="v3_policy")
    policy = next(k for k, label in POLICIES.items() if label == option)
    names = {"v2": "2.0 High sensitivity", **{k + "_" + policy: v for k, v in NAMES.items()}}
    rows = []
    winners = []
    for key, name in names.items():
        m = stats[key]
        passes = m["recall"] >= .80 and m["false_alerts"] < base["false_alerts"]
        if passes:
            winners.append(name)
        rows.append({"Model": name, "Goal": "Reference" if key == "v2" else "Met" if passes else "Missed",
                     "Threshold": f"{m['probability_threshold']:.2%}", "Detected": m["true_alerts"],
                     "False alerts": m["false_alerts"], "Missed": m["missed"],
                     "Precision": f"{m['precision']:.2%}", "Recall": f"{m['recall']:.2%}",
                     "F1": round(m["f1"], 3), "Avg precision": round(m["average_precision"], 3)})
    if winners:
        st.success("Met both targets in the synthetic replay · " + ", ".join(winners))
    else:
        st.info("No challenger met both targets at this setting.")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("The reference stays fixed. Thresholds use 2024 scores. A recall target on 2024 does not "
               "guarantee the same recall on 2025. All results are exploratory.")
    st.subheader("When do alerts go wrong?")
    c1, c2 = st.columns(2)
    selected = c1.selectbox("Compare with 2.0", list(NAMES.values()), index=2, key="v3_model")
    model = next(k for k, name in NAMES.items() if name == selected)
    key = model + "_" + policy
    m = stats[key]
    cols = st.columns(3)
    for col, field, title in zip(cols, ["true_alerts", "false_alerts", "missed"],
                                 ["Detected", "False alerts", "Missed"]):
        col.metric(title, m[field], delta=f"{m[field] - base[field]:+d} vs 2.0",
                   delta_color="normal" if field == "true_alerts" else "inverse", border=True)
    view = c2.selectbox("Group by", ["Weekday", "Holiday coverage", "Holiday date"], key="v3_group")
    if view == "Weekday":
        groups = h.weekday
    elif view == "Holiday coverage":
        groups = h.states.map(lambda n: "Nationwide" if n == 16 else "Regional" if n else "No holiday")
    else:
        h = h[h.states.gt(0)].copy()
        groups = h.delivery_date
    a, b, y = h[key + "_alert"], h.sensitive_alert, h.negative
    data = pd.DataFrame({"Hours": 1, "Negative": y, "2.0 false": b & ~y, "3.0 false": a & ~y,
                         "2.0 missed": ~b & y, "3.0 missed": ~a & y}).groupby(groups).sum()
    if view == "Weekday":
        data.index = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    if view == "Holiday date":
        details = h.drop_duplicates("delivery_date").set_index("delivery_date")[["holiday", "regions"]]
        data = data.join(details)
    data = data.rename_axis(view).reset_index()
    bars = data.melt(id_vars=[view], value_vars=["2.0 false", "3.0 false"], var_name="Series", value_name="Count")
    chart = alt.Chart(bars).mark_bar().encode(
        x=alt.X(view + ":N", sort=data[view].tolist(), title=None,
                axis=alt.Axis(labelAngle=-45 if view == "Holiday date" else 0)),
        xOffset="Series:N", y=alt.Y("Count:Q", title="False alerts (hours)"),
        color=alt.Color("Series:N", scale=alt.Scale(range=["#6D83A0", "#007566"]), title=None),
        tooltip=[view + ":N", "Series:N", "Count:Q"])
    show_chart(chart, height=215)
    st.dataframe(data, hide_index=True, width="stretch")
    st.caption("A regional holiday covers one or more states. Counts give equal weight to each state. "
               "Municipal exceptions are excluded. The price is common to the DE–LU bidding zone.")
    with st.expander("Method and limitations"):
        st.write("Training used 2022–2023. We fitted Platt scaling on 2024 and evaluated on 2025. "
                 "The shared cutoff is the calibrated 2.0 High sensitivity threshold. F2 favours recall. "
                 "The recall rule selects the highest threshold reaching 80% in 2024.")
        st.write("All challengers use seven weekday flags, national holidays, state counts on adjacent days, "
                 "hour, season, residual load 48 and 168 hours earlier, and prior day-ahead prices. "
                 "The previous delivery day's price curve is assumed known at 10:00 on the day before delivery. "
                 "The calendar uses German public holidays.")
        st.write("The extended logistic model also uses changes in working-day status, hourly interactions "
                 "and tighter price clipping. It was explored after reviewing the tree models on 2025. "
                 "Differences cannot be attributed to holidays alone. Independent testing on 2026 is pending.")
    st.download_button("Download all hourly model results (CSV)", h_all.to_csv(index=False),
                       file_name="warning_3_2025_synthetic.csv", mime="text/csv")
