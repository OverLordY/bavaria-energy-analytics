"""Synthetic 2025 weather backtest. The 2024 folds are for threshold selection only."""
from pathlib import Path
import argparse
import gzip
import sys
import hashlib
import json
import duckdb
import numpy as np
import pandas as pd
import lightgbm as lgb
import check_warning_v3 as v3
import check_early_warning as v2

ROOT = Path(__file__).resolve().parents[1]


def synthetic_weather(index):
    """Twelve deterministic weather profiles without price, load or outcome inputs."""
    clock = index.dt.tz_convert("Europe/Berlin")
    hour = clock.dt.hour.to_numpy()
    season = np.sin((clock.dt.day_of_year.to_numpy() - 81) * 2 * np.pi / 365.25)
    t = np.arange(len(index))
    cols = {}
    for i in range(12):
        cloud = 0.78 + 0.16 * np.sin(t / 37 + i) + 0.06 * np.cos(t / 93)
        sun = np.maximum(0, np.cos((hour - 12) * np.pi / 12))
        cols[f"sun_{i}"] = (sun * (650 + 200 * season) * cloud).round(2)
        cols[f"wind_{i}"] = (7 + 3 * np.sin(t / 31 + i / 3) + 2 * np.cos(t / 71) - season).round(2)
        cols[f"temp_{i}"] = (10 + 11 * season + 4 * np.cos((hour - 15) * np.pi / 12) + i / 4).round(2)
    return pd.DataFrame(cols, index=pd.DatetimeIndex(index))


def build(root, holdout=False, annual=None):
    db = (annual[0] if annual else root/'data/local/fixture') / 'history/smard.duckdb'
    rows = v2.read_market(db)
    with duckdb.connect(str(db), read_only=True) as conn:
        actual = conn.execute("""
            select start_utc, pv_mwh/1000 as solar,
                   (wind_onshore_mwh+wind_offshore_mwh)/1000 as wind,
                   net_load_mwh/1000 as demand
            from market.mart_market_hour where market_year between 2022 and 2025
            and market_zone='DE-LU' and power_region='DE' order by start_utc
        """).df()
    assert pd.to_datetime(actual.pop("start_utc"), utc=True).equals(rows.start_utc)
    if holdout:
        end='2027-01-01' if annual else '2026-12-01'
        d=pd.read_csv(annual[0]/'price-drivers'/annual[1]/'price_driver_hours.csv' if annual else root/'data/demo/price-drivers/2026-12-02/price_driver_hours.csv')
        d=d[(d.delivery_year==2026)&(d.delivery_date<end)].copy()
        t=pd.to_datetime(d.start_utc,utc=True)
        local=t.dt.tz_convert('Europe/Berlin')
        assert pd.DatetimeIndex(local).equals(pd.date_range('2026-01-01',end,freq='h',tz='Europe/Berlin',inclusive='left'))
        d['start_utc']=t
        d['decision_utc']=(local.dt.tz_localize(None).dt.normalize()-pd.Timedelta(hours=14)).dt.tz_localize('Europe/Berlin').dt.tz_convert('UTC')
        d['market_year']=2026
        d['month']=local.dt.month
        d['hour']=local.dt.hour
        d['negative']=d.price_eur_mwh.lt(0)
        d['observed_residual_gw']=d.demand_gw-d.wind_gw-d.pv_gw
        rows=pd.concat([rows,d[rows.columns.intersection(d.columns)]],ignore_index=True)
        for lag in (48,168):
            rows[f'lag_{lag}_gw']=rows.observed_residual_gw.shift(lag)
        actual=pd.concat([actual,pd.DataFrame({'demand':d.demand_gw,'wind':d.wind_gw,'solar':d.pv_gw})],ignore_index=True)
    x, meta = v3.features(rows)
    r = rows[rows.delivery_date.ge("2024-03-01")].copy()
    weather = synthetic_weather(r.start_utc)
    assert pd.DatetimeIndex(r.start_utc).equals(weather.index)
    assert weather.shape == (16104+(8760 if annual else 8016)*holdout,36) and np.isfinite(weather).all().all()
    assert (r.start_utc - pd.Timedelta(hours=47) < r.decision_utc).all()
    weather.index = r.index
    w = x.loc[r.index]
    def inputs(prefix):
        frame = weather.filter(regex="^"+prefix+"_").copy()
        frame[prefix+"_mean"] = frame.mean(axis=1)
        return frame
    solar, wind, temp = map(inputs, ["sun","wind","temp"])
    solar["hour"] = w.hour
    wind["wind_power"] = wind.iloc[:,:12].clip(3,13).pow(3).mean(axis=1)
    demand = w.drop(columns=["lag48","lag168"]).join(temp.temp_mean)
    for lag in (48,168):
        demand[f"demand_{lag}"] = actual.demand.shift(lag).loc[r.index]
    cal = r.market_year.eq(2024)
    test = ~cal
    assert cal.sum()==7344 and test.sum()==8760+(8760 if annual else 8016)*holdout
    folds = (r.month - 3)//2
    for target, features in [("solar",solar),("wind",wind),("demand",demand)]:
        forecasts = pd.Series(np.nan,index=r.index)
        for block in ([None] if holdout else [0,1,2,3,4,None]):
            predict = test if block is None else cal & folds.eq(block)
            fit = cal & ~predict
            if block is not None:
                # A guard week also removes subsequent training rows using held-out demand lags.
                fit &= ~r.index.to_series().between(r.index[predict].min()-168, r.index[predict].max()+168)
            assert not (fit & test).any()
            model = lgb.LGBMRegressor(n_estimators=140,num_leaves=15,learning_rate=.05,
                        min_child_samples=35,random_state=73,n_jobs=2,deterministic=True,
                        force_col_wise=True,verbosity=-1)
            model.fit(features.loc[fit],actual.loc[features.index[fit],target])
            forecasts.loc[predict] = model.predict(features.loc[predict]).clip(0)
        if target=="solar":
            forecasts[solar.sun_mean<=0]=0
        assert np.isfinite(forecasts[test]).all()
        r[target+"_gw"] = forecasts.round(7)
    r["forecast_gw"] = (r.demand_gw - r.solar_gw - r.wind_gw).round(7)
    r["radiation"] = solar.sun_mean
    r["wind_ms"] = wind.wind_mean
    r["temperature"] = temp.temp_mean
    r["national"] = meta.national.loc[r.index]
    out=r.loc[test,["delivery_local","delivery_date","decision_utc","price_eur_mwh","negative",
                    "national","radiation","wind_ms","temperature","solar_gw","wind_gw","demand_gw",
                    "forecast_gw","observed_residual_gw"]].copy()
    if holdout:
        design=v3.logistic_features(x)
        train=rows.loc[design.index].market_year.le(2023)
        model=v3.make_pipeline(v3.StandardScaler(),v3.LogisticRegression(alpha=50,max_iter=1000))
        model.fit(design[train],rows.loc[design[train].index,'negative'])
        folder=root/'data/demo/early-warning/2026-12-02'
        limit=json.loads((folder/'warning_v3.json').read_text())['comparison']['logit_fixed']['threshold']
        out=r[r.market_year.eq(2026)][['start_utc','price_eur_mwh','forecast_gw']].copy()
        out['v3']=model.predict_proba(design.loc[out.index])[:,1]>=limit
        out.loc[r.delivery_date.between('2026-04-07','2026-04-10'),'forecast_gw']=np.nan
        return out.reset_index(drop=True)
    base = pd.read_csv(root/'data/demo/early-warning/2026-12-02/warning_v3.csv.gz')
    assert base.delivery_local.tolist()==out.delivery_local.tolist()
    assert np.allclose(base.price_eur_mwh, out.price_eur_mwh)
    assert base.negative.tolist()==out.negative.tolist()
    out["v3"] = base.logit_fixed_alert.to_numpy()
    metrics = {}
    for goal in [80,85,87.5,90]:
        limit = -v3.operating_point(-r.forecast_gw[cal],r.negative[cal],goal)
        name = f"v4_{goal}".replace(".", "_")
        out[name] = out.forecast_gw.le(limit)
        metrics[name] = dict(limit=limit, calibration_recall=float(r.forecast_gw[cal & r.negative].le(limit).mean()))
    metrics["v3"]={}
    for name,m in metrics.items():
        a,y = out[name],out.negative
        m.update(tp=int((a&y).sum()),fp=int((a&~y).sum()),fn=int((~a&y).sum()),
                 recall=float(a[y].mean()),precision=float(y[a].mean()),
                 holiday_fp=int((a&~y&out.national.eq(1)).sum()))
        print(name,m)
    mae={k:float((out[k+"_gw"]-actual.loc[out.index,k]).abs().mean()) for k in ["solar","wind","demand"]}
    mae["residual"]=float((out.forecast_gw-out.observed_residual_gw).abs().mean())
    print(mae)
    out["decision_utc"] = out.decision_utc.astype(str)
    return out.reset_index(drop=True), dict(metrics=metrics, mae=mae, year=2025,
        calibration_hours=int(cal.sum()), data_status="synthetic", weather="12 synthetic profiles")


def main():
    from streamlit.testing.v1 import AppTest
    sys.path.insert(0, str(ROOT / "streamlit_app"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    expected, meta = build(ROOT)
    folder = ROOT / "data/demo/early-warning/2026-12-02"
    path = folder / "warning_v4.csv.gz"
    manifest = folder / "warning_v4.json"
    if args.write:
        csv = expected.to_csv(index=False, float_format="%.10g", lineterminator="\n")
        path.write_bytes(gzip.compress(csv.encode(), mtime=0))
        meta["hours_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf8", newline="\n")
    h = pd.read_csv(path)
    info = json.loads(manifest.read_text())
    assert info["hours_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert info["data_status"] == "synthetic" and info["year"] == 2025
    assert info["calibration_hours"] == 7344
    pd.testing.assert_frame_equal(h, expected, check_dtype=False, atol=1e-6, rtol=1e-6)
    for name, stats in meta["metrics"].items():
        for field, value in stats.items():
            assert np.isclose(info["metrics"][name][field], value, atol=1e-6)
    for field, value in meta["mae"].items():
        assert np.isclose(info["mae"][field], value, atol=1e-6)
    assert h.negative.sum()==51 and h.negative.equals(h.price_eur_mwh.lt(0))
    assert h.delivery_local.nunique()==8760
    assert (h.forecast_gw-h.demand_gw+h.solar_gw+h.wind_gw).abs().max()<1e-6
    replay=build(ROOT,True)
    demo=folder/'validation_2026.csv.gz'
    if args.write:
        demo.write_bytes(gzip.compress(replay.to_csv(index=False,lineterminator="\n").encode(),mtime=0))
    pd.testing.assert_frame_equal(pd.read_csv(demo,parse_dates=['start_utc']), replay,check_dtype=False,atol=1e-6)
    assert len(replay)==8016 and replay.forecast_gw.count()==7920
    app=AppTest.from_file(str(ROOT/"streamlit_app/cloud.py"),default_timeout=45).run()
    app.segmented_control(key="section").set_value("Negative-price early warning").run()
    assert not app.exception and not app.error
    assert "Synthetic 2026" in app.info[0].value or any("Synthetic 2026" in i.value for i in app.info)
    assert len(app.dataframe[1].value)==11
    assert int(app.metric[1].value)==int(((replay.forecast_gw<=info['metrics']['v4_87_5']['limit']) & (replay.price_eur_mwh<0)).sum())
    app.radio(key="warning_version").set_value("4.0 · Weather & generation").run()
    assert any("Synthetic 2025" in notice.value for notice in app.info)
    for choice in app.radio(key="weather_target").options:
        app.radio(key="weather_target").set_value(choice).run()
        assert not app.exception and not app.error
        k="v4_"+choice[:-1].replace(".","_")
        m=info['metrics'][k]
        assert h[k].equals(h.forecast_gw.le(m['limit']))
        assert m['fp']==(h[k]&~h.negative).sum()==int(app.metric[1].value)
        assert m['tp']==(h[k]&h.negative).sum()==int(app.metric[2].value)
        table=app.dataframe[-1].value
        assert len(table)==12 and table['4.0 false'].sum()==m['fp'] and table['4.0 missed'].sum()==m['fn']
        assert len(app.get('vega_lite_chart'))==1
        print(choice,m['fp'],m['recall'])
    for date,n in [('2025-03-30',23),('2025-10-26',25)]:
        app.selectbox(key='weather_date').set_value(date).run()
        assert app.dataframe[1].value['Hour'].nunique()==n
        print(date,n)
    for page in ["3.0 · Model comparison","2.0 · Calibrated replay"]:
        app.radio(key="warning_version").set_value(page).run()
        assert not app.error and not app.exception
        print(page,'OK')


if __name__ == "__main__":
    main()
