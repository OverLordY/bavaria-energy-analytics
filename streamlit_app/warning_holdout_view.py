"""Synthetic frozen 2026 validation."""
import hashlib
import json
import altair as alt
import pandas as pd
import streamlit as st


def render(folder, show_chart):
    st.header("Negative-price early warning 4.0 · 2026 validation")
    st.caption("1 January – 30 November 2026 · DE–LU day-ahead prices · Europe/Berlin · synthetic replay")
    st.info("Synthetic 2026 replay · simulated inputs and outcomes. See the [historical results](https://github.com/OverLordY/bavaria-energy-analytics#validation-for-januarynovember-2026).")
    path=folder/'validation_2026.csv.gz'
    h=pd.read_csv(path)
    h['delivery_date']=pd.to_datetime(h.start_utc,utc=True).dt.tz_convert('Europe/Berlin').dt.strftime('%Y-%m-%d')
    h['available']=h.forecast_gw.notna()
    h['negative']=h.price_eur_mwh.lt(0)
    a=h[h.available].copy()
    key='v4_87_5'
    config={'thresholds':{k:m['limit'] for k,m in json.loads((folder/'warning_v4.json').read_text())['metrics'].items() if k!='v3'}}
    for k,t in config['thresholds'].items():
        a[k]=a.forecast_gw.le(t)
    y=a.negative
    def result(k,label):
        f=a[k]
        return {'Model':label,'Detected':int((y&f).sum()),'False alerts':int((~y&f).sum()),
                'Missed':int((y&~f).sum()),'Recall':f'{f[y].mean():.2%}','Precision':f'{y[f].mean():.2%}'}
    st.subheader("Frozen comparison · same delivery hours")
    st.caption(f"3.0 fixed logistic threshold · 4.0 forecast residual load ≤ "
               f"{config['thresholds'][key]:.4f} GW · 87.5% calibration target fixed before scoring 2026.")
    cols=st.columns(3)
    cols[0].metric('4.0 recall',f'{a[key][y].mean():.2%}',f'{100*(a[key][y].mean()-a.v3[y].mean()):+.2f} pp vs 3.0',border=True)
    for col,mask,title in [(cols[1],y,'Detected negative hours'),(cols[2],~y,'False alerts')]:
        value=int(a[key][mask].sum())
        col.metric(title,value,f'{value-int(a.v3[mask].sum()):+d} vs 3.0',border=True,
                   delta_color='inverse' if title=='False alerts' else 'normal')
    st.dataframe(pd.DataFrame([result('v3','3.0 · logistic'),result(key,'4.0 · primary')]),hide_index=True,width='stretch')
    st.caption("Synthetic price dips follow calendar rules. These results demonstrate the workflow only.")
    st.warning(f"Matched {len(a):,} of {len(h):,} hours, including {int(y.sum())} of {int(h.negative.sum())} negative hours. "
               "Both models exclude the simulated 96-hour weather outage on 7–10 April.")
    st.subheader("Monthly errors · matched hours")
    month=h.delivery_date.str[:7].rename('Month')
    m=pd.DataFrame({'Market h':1,'Compared h':h.available,'Negative h':h.negative,
                    'Compared negative h':h.negative & h.available}).groupby(month).sum()
    for k,name in [('v3','3.0'),(key,'4.0')]:
        m[name+' false']=(a[k]&~y).groupby(month).sum()
        m[name+' missed']=(~a[k]&y).groupby(month).sum()
    m=m.reset_index()
    metric=st.radio('Monthly measure',['False alerts','Missed negative hours'],horizontal=True)
    suffix=' false' if metric=='False alerts' else ' missed'
    data=m.melt(id_vars='Month',value_vars=['3.0'+suffix,'4.0'+suffix],var_name='Model',value_name='Hours')
    data['Model']=data.Model.str[:3]
    chart=alt.Chart(data).mark_bar().encode(x=alt.X('Month:N',axis=alt.Axis(labelAngle=-35)),
        xOffset='Model:N',y='Hours:Q',color=alt.Color('Model:N',scale=alt.Scale(range=['#59649C','#007566'])),
        tooltip=['Month','Model','Hours'])
    show_chart(chart,height=240)
    st.dataframe(m,hide_index=True,width='stretch')
    with st.expander("All pre-existing thresholds and full 3.0 coverage"):
        st.caption("Targets refer to March–December 2024 calibration. No fitting or threshold changes in 2026.")
        st.dataframe(pd.DataFrame([result(k,f"{k[3:].replace('_','.')}% · {t:.4f} GW")
            for k,t in config['thresholds'].items() if k!='v3']),hide_index=True,width='stretch')
        st.write(f"3.0 alone on all {len(h):,} hours detected {int((h.v3&h.negative).sum())} negative hours "
                 f"with {int((h.v3&~h.negative).sum())} false alerts. This includes the weather gap.")
    st.download_button('Download synthetic validation (CSV)',h.to_csv(index=False),file_name='synthetic_validation_2026.csv',mime='text/csv')
