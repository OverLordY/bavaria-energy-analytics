"""Reproduce the 2025 model comparison using the synthetic SMARD fixture."""
import argparse
import hashlib
import json
from pathlib import Path

import holidays
import lightgbm
import numpy as np
import pandas as pd
import sklearn
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.ensemble import RandomForestClassifier

import check_early_warning as v2

ROOT = Path(__file__).resolve().parents[1]
SEED = 73
TARGETS = (80, "f2", "fixed")


def calendar_data(days):
    years = range(2021, 2027)
    national = holidays.DE(years=years, language="de")
    states = [s for s in holidays.DE.subdivisions if len(s) == 2]
    assert len(states) == 16
    regional = {s: holidays.DE(years=years, subdiv=s, language="de") for s in states}
    records = []
    for day in days.unique():
        key = day.date()
        affected = [s for s, cal in regional.items() if key in cal]
        names = sorted({regional[s][key] for s in affected})
        records.append([day, national.get(key, " / ".join(names)), int(key in national),
                        len(affected), ", ".join(affected)])
    return pd.DataFrame(records, columns=["date", "holiday", "national", "states", "regions"]).set_index("date")


def features(rows):
    day = pd.to_datetime(rows.delivery_date)
    wd = day.dt.day_of_week
    calendar = calendar_data(pd.concat([day, pd.Series([day.max() + pd.Timedelta(days=1)])]))
    meta = calendar.reindex(day).set_axis(rows.index)
    meta["weekday"] = wd
    prior = day - pd.Timedelta(days=1)
    price = rows.price_eur_mwh
    prev = price.groupby([day, rows.hour]).mean().reindex(
        pd.MultiIndex.from_arrays([prior, rows.hour])).set_axis(rows.index)
    week = price.shift(168)
    phase = 2 * np.pi * day.dt.day_of_year / 365.25
    x = pd.DataFrame(dict(hour=rows.hour, weekend=wd.ge(5).astype(int),
                          season_sin=np.sin(phase), season_cos=np.cos(phase),
                          lag48=rows.lag_48_gw, lag168=rows.lag_168_gw,
                          previous=prev.fillna(week).clip(-50, 150), weekly=week.clip(-50, 150),
                          national=meta.national, states=meta.states,
                          yesterday_states=prior.map(calendar.states),
                          tomorrow_states=(day + pd.Timedelta(days=1)).map(calendar.states).fillna(0)))
    x = pd.concat([x, pd.get_dummies(wd, prefix="weekday", dtype=int)], axis=1)
    # D-1 delivery prices are assumed known from the D-2 auction.
    for name in ("min", "mean", "max"):
        x["previous_" + name] = prior.map(price.groupby(day).agg(name))
    x["previous_noon"] = prior.map(price[rows.hour.between(11, 15)].groupby(day).mean())
    x["solar_hour"] = (rows.hour - 13).abs()
    x = x.iloc[168:].copy()
    if not np.isfinite(x).all().all():
        raise ValueError("Incomplete features")
    return x, meta


def operating_point(scores, labels, target):
    groups = v2.score_groups(scores, labels)
    return float(groups[groups.tp * 100 >= target * int(labels.sum())].index[0])


def logistic_features(x):
    extended = x.copy()
    work = (extended.weekend == 0) & (extended.national == 0)
    prior_work = (extended.weekday_0 + extended.weekday_6 == 0) & (extended.yesterday_states < 16)
    extended["work_change"] = work.astype(int) - prior_work.astype(int)
    extended["previous_work"] = prior_work.astype(int)
    extended["previous"] = extended.previous.clip(-20, 100)
    extended["weekly"] = extended.weekly.clip(-20, 100)
    hour = pd.get_dummies(extended.hour, prefix="hour", dtype=int)
    extended = pd.concat([extended, hour], axis=1)
    for feature in ["season_sin", "season_cos", "work_change", "weekend"]:
        extended = pd.concat([extended, hour.mul(extended[feature], axis=0).add_prefix(feature)], axis=1)
    return extended


def compare(rows):
    baseline, old = v2.backtest(rows)
    x, meta = features(rows)
    sample = rows.loc[x.index]
    train = sample.market_year.le(2023)
    cal = sample.market_year.eq(2024)
    test = sample.market_year.eq(2025)
    y = sample.negative
    out = baseline[["delivery_local", "delivery_date", "price_eur_mwh", "negative",
                    "probability", "sensitive_alert"]].join(meta)
    stats = {"v2": old["comparison"]["sensitive"]}
    models = {
        "lightgbm": lightgbm.LGBMClassifier(n_estimators=140, learning_rate=0.04, num_leaves=12,
            min_child_samples=50, reg_lambda=2, random_state=SEED, n_jobs=2, verbosity=-1,
            deterministic=True, force_col_wise=True),
        "forest": RandomForestClassifier(n_estimators=300, min_samples_leaf=8,
            max_features="sqrt", random_state=SEED, n_jobs=2),
    }
    extended = logistic_features(x)
    models["logit"] = make_pipeline(StandardScaler(), LogisticRegression(alpha=50, max_iter=1000))
    for key, model in models.items():
        design = extended if key == "logit" else x
        model.fit(design[train], y[train])
        raw = pd.Series(np.round(model.predict_proba(design[~train])[:, 1], 10), index=x[~train].index)
        valid, held = raw.loc[y[cal].index], raw.loc[y[test].index]
        coef = v2.fit_calibrator(valid, y[cal])
        out[key + "_probability"] = v2.calibrated(held, coef)
        for target in TARGETS:
            name = f"{key}_{target}"
            if target == "fixed":
                limit = stats["v2"]["probability_threshold"]
                threshold = float(1 / (1 + np.exp(-(np.log(limit / (1 - limit)) - coef[0]) / coef[1])))
            elif target == "f2":
                groups = v2.score_groups(valid, y[cal])
                threshold = float((groups.tp / (groups.alerts + 4 * y[cal].sum())).idxmax())
            else:
                threshold = operating_point(valid, y[cal], target)
            stats[name] = v2.measures(held, y[test], threshold)
            stats[name]["cal_recall"] = float(valid[y[cal]].ge(threshold).mean())
            stats[name]["probability_threshold"] = float(v2.calibrated([threshold], coef)[0])
            out[name + "_alert"] = held.ge(threshold)
    return out, stats


def main():
    import gzip
    from streamlit.testing.v1 import AppTest

    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="Update the synthetic Cloud data")
    args = parser.parse_args()
    folder = ROOT / "data/demo/early-warning/2026-12-02"
    rows = v2.read_market(ROOT / "data/local/fixture/history/smard.duckdb")
    out, stats = compare(rows)
    baseline = pd.read_csv(folder / "early_warning_hours.csv.gz")
    shared = baseline.columns.intersection(out.columns)
    pd.testing.assert_frame_equal(out[shared].reset_index(drop=True), baseline[shared], check_dtype=False)
    assert len(out) == 8760 and out.negative.sum() == 51
    path = folder / "warning_v3.csv.gz"
    manifest = folder / "warning_v3.json"
    if args.write:
        csv = out.to_csv(index=False, float_format="%.12g", lineterminator="\n")
        path.write_bytes(gzip.compress(csv.encode(), mtime=0))
        info = dict(data_status="synthetic", year=2025, comparison=stats,
                    hours_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    versions=dict(holidays=holidays.__version__, lightgbm=lightgbm.__version__,
                                  sklearn=sklearn.__version__))
        manifest.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8", newline="\n")
    h = pd.read_csv(path, keep_default_na=False)
    info = json.loads(manifest.read_text())
    assert info["data_status"] == "synthetic" and info["year"] == 2025
    assert info["hours_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert h[h.national == 1].delivery_date.nunique() == 9
    assert h[h.states > 0].delivery_date.nunique() == 20
    assert h.loc[h.delivery_date.eq("2025-01-06"), "states"].eq(3).all()
    assert h.loc[h.delivery_date.eq("2025-10-03"), "states"].eq(16).all()
    # Check each published decision and the rebuilt models independently.
    for frame, summary in ((out, stats), (h, info["comparison"])):
        for key, item in summary.items():
            field = "sensitive_alert" if key == "v2" else key + "_alert"
            a, y = frame[field], frame.negative
            assert (a & y).sum() == item["true_alerts"]
            assert (a & ~y).sum() == item["false_alerts"]
            assert (~a & y).sum() == item["missed"]
            if key.endswith("_80"):
                assert item["cal_recall"] >= .80
    pd.testing.assert_frame_equal(out.reset_index(drop=True), h, check_dtype=False,
                                  check_exact=False, atol=1e-6, rtol=1e-5)
    app = AppTest.from_file(str(ROOT / "streamlit_app/cloud.py"), default_timeout=45).run()
    app.segmented_control(key="section").set_value("Negative-price early warning").run()
    assert not app.exception and not app.error
    assert any("Synthetic 2025" in notice.value for notice in app.info)
    app.radio(key="warning_version").set_value("3.0 · Model comparison").run()
    for policy in app.radio(key="v3_policy").options:
        app.radio(key="v3_policy").set_value(policy).run()
        assert len(app.dataframe[0].value) == 4
        for name in app.selectbox(key="v3_model").options:
            app.selectbox(key="v3_model").set_value(name).run()
            for view, n in zip(app.selectbox(key="v3_group").options, [7, 3, 20], strict=True):
                app.selectbox(key="v3_group").set_value(view).run()
                assert not app.exception and not app.error
                frame = app.dataframe[1].value
                assert len(frame) == n
                assert len(app.get("vega_lite_chart")) == 1
                if n != 20:
                    assert frame.Hours.sum() == 8760
                    assert frame["3.0 false"].sum() == int(app.metric[1].value.replace(",", ""))
        print(policy, "OK")


if __name__ == "__main__":
    main()
