"""Synthetic weather and generation backtest."""
import hashlib
import json
import altair as alt
import pandas as pd
import streamlit as st

NAMES={"v4_80":"80%", "v4_85":"85%", "v4_87_5":"87.5%", "v4_90":"90%"}


def render_weather(folder, show_chart):
    st.header("Negative-price early warning 4.0")
    st.info("Synthetic 2025 replay · 8,760 hours · simulated weather, generation, demand and prices")
    st.markdown("Synthetic price dips follow calendar rules independent of weather. "
                "[Historical SMARD and ICON-EU results](https://github.com/OverLordY/bavaria-energy-analytics"
                "#historical-weather-backtest-for-2025)")
    try:
        info=json.loads((folder/"warning_v4.json").read_text(encoding="utf8"))
        path=folder/"warning_v4.csv.gz"
        if hashlib.sha256(path.read_bytes()).hexdigest()!=info["hours_sha256"]:
            raise ValueError("Hourly data and manifest differ")
        h=pd.read_csv(path)
        if info["data_status"]!="synthetic" or info["year"]!=2025 or len(h)!=8760 or h.delivery_local.nunique()!=8760:
            raise ValueError("Incomplete 2025 delivery calendar")
    except (OSError,ValueError,KeyError) as err:
        st.error(f"Cannot verify weather replay. {err}")
        return
    stats=info["metrics"]
    base=stats["v3"]
    choice=st.radio("Target recall for threshold selection on March–December 2024",
                    list(NAMES.values()),index=2,horizontal=True,key="weather_target")
    key=next(k for k in NAMES if NAMES[k]==choice)
    m=stats[key]
    st.caption(f"Alert when forecast residual load is at most {m['limit']:.2f} GW. "
               "The selected target applies to 2024. The performance below is for 2025.")
    cols=st.columns(3)
    cols[0].metric("2025 recall",f"{m['recall']:.2%}",f"{100*(m['recall']-base['recall']):+.2f} pp vs 3.0",border=True)
    for col, field, title in zip(cols[1:],["fp","tp"],["False alerts","Detected negative hours"]):
        col.metric(title,m[field],f"{m[field]-base[field]:+d} vs 3.0",border=True,
                   delta_color="inverse" if field=="fp" else "normal")
    passed=m["fp"]<400 and m["recall"]>=.8
    st.write(("**Met**" if passed else "**Missed**")+" the 2025 goal of fewer than 400 false alerts "
             "and at least 80% recall across 51 synthetic negative hours.")
    st.caption("Synthetic results illustrate the method. The historical 87.5% setting was explored after reviewing 2025.")
    table=[]
    for k,label in {"v3":"3.0 · Logistic + calendar",**NAMES}.items():
        a=stats[k]
        table.append({"Model / target":label if k=="v3" else "4.0 · "+label,
                      "Limit GW":round(a["limit"],2) if k!="v3" else None,
                      "Detected":a["tp"],"False":a["fp"],"Missed":a["fn"],
                      "Recall":f"{a['recall']:.2%}","Precision":f"{a['precision']:.2%}",
                      "False on national holidays":a["holiday_fp"]})
    st.dataframe(pd.DataFrame(table),hide_index=True,width="stretch")
    st.subheader("Daily forecast and outcome")
    days=h.delivery_date.unique().tolist()
    date=st.selectbox("Delivery date",days,index=days.index(h.loc[h.negative,"delivery_date"].iloc[0]),
                      key="weather_date")
    day=h[h.delivery_date.eq(date)].copy()
    day["Hour"]=day.delivery_local.map(lambda s:s[11:16]+" UTC"+s[-6:])
    day["Outcome"]="Correct silence"
    day.loc[day[key],"Outcome"]="False alert"
    day.loc[day.negative,"Outcome"]="Missed"
    day.loc[day.negative & day[key],"Outcome"]="Detected"
    x=alt.X("Hour:N",sort=day.Hour.tolist(),axis=alt.Axis(labelAngle=-45))
    data=day.rename(columns={"forecast_gw":"Forecast","observed_residual_gw":"Simulated"}).melt(
        id_vars=["Hour","Outcome","price_eur_mwh"],value_vars=["Forecast","Simulated"],var_name="Series",value_name="GW")
    lines=alt.Chart(data).mark_line(point=True).encode(x=x,y=alt.Y("GW:Q",title="Synthetic residual load (GW)"),
        color=alt.Color("Series:N",scale=alt.Scale(range=["#007566","#59649C"])),
        tooltip=["Hour:N","Series:N",alt.Tooltip("GW:Q",format=".2f"),"Outcome:N",
                 alt.Tooltip("price_eur_mwh:Q",title="Synthetic €/MWh",format=".2f")])
    rule=alt.Chart(pd.DataFrame({"limit":[m["limit"]]})).mark_rule(color="#BF6228",strokeDash=[6,4]).encode(y="limit:Q")
    show_chart(lines+rule,height=260)
    st.caption("Orange dashed line · alert threshold. Prices and observed residual load are shown for evaluation.")
    fields={"Hour":"Hour","Outcome":"Outcome","price_eur_mwh":"Synthetic €/MWh","solar_gw":"PV GW",
            "wind_gw":"Wind GW","demand_gw":"Demand GW","forecast_gw":"Residual GW",
            "radiation":"W/m²","wind_ms":"Wind m/s","temperature":"°C"}
    st.dataframe(day[list(fields)].rename(columns=fields).round(2),hide_index=True,width="stretch")
    st.caption("PV, wind generation and demand are model forecasts. Weather columns average 12 synthetic locations.")
    st.subheader("Monthly errors")
    y=h.negative
    monthly=pd.DataFrame({"Hours":1,"Negative":y,"3.0 false":h.v3 & ~y,"4.0 false":h[key]&~y,
                          "3.0 missed":~h.v3&y,"4.0 missed":~h[key]&y}).groupby(
                          h.delivery_date.str[:7].rename("Month")).sum().reset_index()
    st.dataframe(monthly,hide_index=True,width="stretch")
    with st.expander("Forecast sources and timing"):
        st.write("Synthetic weather uses seasonal and hourly cycles and twelve deterministic profiles. "
                 "The generation, demand and price targets come from the shared synthetic warehouse.")
        st.write("Three LightGBM regressors estimate PV, combined wind and demand. Residual load equals "
                 "demand minus PV and wind. The demand model also uses calendar effects, earlier demand "
                 "and prior day-ahead prices.")
        st.write("Five two-month validation blocks with a seven-day buffer generate out-of-fold predictions "
                 "on 7,344 hours in 2024. Training can use later blocks within 2024. Final models use "
                 "March–December 2024 only. Coverage in 2025 is 8,760 hours.")
        st.write("2025 mean absolute error · "+" · ".join(f"{k} {v:.2f} GW" for k,v in info["mae"].items()))
    st.download_button("Download synthetic 2025 replay (CSV)", h.to_csv(index=False),
                       file_name="warning_v4_synthetic_2025.csv", mime="text/csv")
