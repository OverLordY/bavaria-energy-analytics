"""Backtest a pre-auction residual-load forecast on synthetic SMARD hourly marts."""

import sys
from math import isclose
import gzip
import hashlib
import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BERLIN = "Europe/Berlin"
LAGS = (48, 168)
HOURS_BY_YEAR = {2022: 8760, 2023: 8760, 2024: 8784, 2025: 8760}
METHODS = {"calendar": "Month × hour", "residual": "Forecast residual load"}


def read_market(path):
    with duckdb.connect(str(path), read_only=True) as db:
        mode = db.execute("SELECT DISTINCT mode FROM raw.smard_window").fetchall()
        if mode != [("synthetic",)]:
            raise ValueError(f"Expected a synthetic SMARD warehouse, got {mode}")
        rows = db.execute("""
            SELECT start_utc, market_year, price_basis, price_eur_mwh::DOUBLE AS price_eur_mwh,
                   residual_load_mwh::DOUBLE / 1000 AS observed_residual_gw
            FROM market.mart_market_hour
            WHERE market_year BETWEEN 2022 AND 2025 AND market_zone = 'DE-LU' AND power_region = 'DE'
            ORDER BY start_utc
        """).df()
    utc = pd.to_datetime(rows.pop("start_utc"), utc=True)
    expected = pd.date_range("2022-01-01", "2026-01-01", freq="h", tz=BERLIN, inclusive="left").tz_convert("UTC")
    if not pd.DatetimeIndex(utc).equals(expected):
        raise ValueError("Expected uninterrupted UTC delivery hours for 2022–2025")
    if not np.isfinite(rows[["price_eur_mwh", "observed_residual_gw"]]).all().all():
        raise ValueError("Missing or non-finite prices or residual load")
    local = utc.dt.tz_convert(BERLIN)
    if not rows.market_year.eq(local.dt.year).all():
        raise ValueError("The warehouse year does not match the Berlin delivery calendar")
    rows["start_utc"] = utc
    rows["delivery_local"] = local.map(lambda stamp: stamp.isoformat())
    rows["delivery_date"] = local.dt.strftime("%Y-%m-%d")
    rows["month"] = local.dt.month
    rows["hour"] = local.dt.hour
    rows["negative"] = rows.price_eur_mwh.lt(0)
    # Anchor the decision time to the previous local calendar day, across both DST transitions.
    local_midnight = local.dt.tz_localize(None).dt.normalize()
    cutoff = (local_midnight - pd.Timedelta(hours=14)).dt.tz_localize(BERLIN).dt.tz_convert("UTC")
    rows["decision_utc"] = cutoff
    for lag in LAGS:
        lag_ready = utc.shift(lag) + pd.Timedelta(hours=2)  # interval end plus one hour
        if not (lag_ready.iloc[lag:] < cutoff.iloc[lag:]).all():
            raise ValueError(f"Lag {lag} includes an hour unavailable at the decision cutoff")
        rows[f"lag_{lag}_gw"] = rows.observed_residual_gw.shift(lag)
    return rows


def score_groups(scores, labels):
    # Every tied score gets the same decision at a given threshold.
    data = pd.DataFrame({"score": scores, "label": labels.astype(int)})
    groups = data.groupby("score", sort=True).label.agg(["sum", "count"]).sort_index(ascending=False)
    groups["tp"] = groups["sum"].cumsum()
    groups["alerts"] = groups["count"].cumsum()
    return groups


def choose_threshold(scores, labels):
    groups = score_groups(scores, labels)
    f1 = 2 * groups.tp / (groups.alerts + int(labels.sum()))
    # If multiple thresholds tie, select the one with fewer alerts.
    return float(f1.idxmax())


def measures(scores, labels, threshold):
    flags = scores.ge(threshold)
    tp = int((flags & labels).sum())
    fp = int((flags & ~labels).sum())
    fn = int((~flags & labels).sum())
    groups = score_groups(scores, labels)
    positives = int(labels.sum())
    ap = ((groups["sum"] / positives) * (groups.tp / groups.alerts)).sum() if positives else 0
    return {
        "threshold": threshold, "alerts": tp + fp, "true_alerts": tp,
        "false_alerts": fp, "missed": fn, "true_negatives": len(labels) - tp - fp - fn,
        "precision": tp / (tp + fp) if tp + fp else 0,
        "recall": tp / (tp + fn) if tp + fn else 0,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0,
        "average_precision": float(ap),
    }


MODES = {"conservative": 0.5, "balanced": 1.0, "sensitive": 2.0}


def logit_design(score):
    p = np.clip(np.asarray(score, dtype=float), 1e-12, 1 - 1e-12)
    return np.column_stack((np.ones(len(p)), np.log(p) - np.log1p(-p)))


def fit_calibrator(scores, labels):
    # Logistic recalibration on the held-out 2024 logits only.
    x = logit_design(scores)
    coef = np.array([0., 1.])
    for _ in range(60):
        prob = 1 / (1 + np.exp(-x @ coef))
        step = np.linalg.solve(x.T @ ((prob * (1 - prob))[:, None] * x),
                               x.T @ (labels.to_numpy(float) - prob))
        coef += step
        if np.max(np.abs(step)) < 1e-10:
            if not np.isfinite(coef).all() or coef[1] <= 0:
                raise ValueError("Calibration must preserve the order of the scores")
            return coef
    raise ValueError("Calibration failed to converge")


def calibrated(scores, coef):
    return 1 / (1 + np.exp(-logit_design(scores) @ coef))


def probability_metrics(score, labels):
    y = labels.to_numpy(float)
    p = np.asarray(score, dtype=float)
    if not np.isfinite(p).all() or not ((p > 0) & (p < 1)).all():
        raise ValueError("Invalid replay probabilities")
    groups = np.minimum((p * 10).astype(int), 9)
    return {
        "brier": float(np.mean((p - y)**2)),
        "log_loss": float(-np.mean(y * np.log(p) + (1 - y) * np.log1p(-p))),
        "ece": float(np.abs(np.bincount(groups, weights=p-y)).sum() / len(y)),
        "mean": float(p.mean()),
    }


def logistic_replay(rows, test, comparison):
    # The full D-1 delivery price curve clears on D-2. Match by Berlin clock hour.
    date = pd.to_datetime(rows.delivery_date)
    previous = rows.groupby([date, rows.hour]).price_eur_mwh.mean().reindex(
        pd.MultiIndex.from_arrays([date - pd.Timedelta(days=1), rows.hour])
    )
    week = rows.price_eur_mwh.shift(168)
    previous = pd.Series(previous.to_numpy(), index=rows.index)
    phase = 2 * np.pi * date.dt.day_of_year / 365.25
    features = pd.DataFrame({
        "weekend": (date.dt.day_of_week >= 5).astype(int),
        "sunday": (date.dt.day_of_week == 6).astype(int),
        "season_sin": np.sin(phase), "season_cos": np.cos(phase),
        "lag_48_gw": rows.lag_48_gw, "lag_168_gw": rows.lag_168_gw,
        "previous_price": previous.fillna(week).clip(-50, 150),
        "week_price": week.clip(-50, 150),
    }).iloc[168:]
    if not np.isfinite(features).all().all():
        raise ValueError("Incomplete regression inputs")
    sample = rows.loc[features.index]
    train = sample.market_year.le(2023)
    cal = sample.market_year.eq(2024)
    center, scale = features[train].mean(), features[train].std()
    hours = pd.get_dummies(sample.hour, prefix="hour", dtype=float)
    design = np.column_stack([np.ones(len(sample)), (features - center) / scale, hours])
    x = design[train]
    y = sample.negative[train].to_numpy(dtype=float)
    # Newton iterations for logistic loss plus 0.5 * ||w||², including intercept.
    w = np.zeros(x.shape[1])
    for _ in range(50):
        q = 1 / (1 + np.exp(-x @ w))
        hessian = x.T @ ((q * (1 - q))[:, None] * x) + np.eye(len(w))
        step = np.linalg.solve(hessian, x.T @ (y - q) - w)
        w += step
        if np.max(np.abs(step)) < 1e-10:
            break
    else:
        raise ValueError("Regression failed to converge")
    score = pd.Series(np.round(1 / (1 + np.exp(-design @ w)), 10), index=sample.index)
    test["logistic_score"] = score.loc[test.index]
    test["previous_price_fallback"] = previous.loc[test.index].isna()
    labels = sample.loc[cal, "negative"]
    coef = fit_calibrator(score[cal], labels)
    test["probability"] = calibrated(test.logistic_score, coef)
    groups = score_groups(score[cal], labels)
    for mode, beta in MODES.items():
        objective = (1 + beta**2) * groups.tp / (groups.alerts + beta**2 * labels.sum())
        threshold = float(objective.idxmax())
        test[mode + "_alert"] = test.logistic_score.ge(threshold)
        comparison[mode] = measures(test.logistic_score, test.negative, threshold)
        limit = float(calibrated([threshold], coef)[0])
        comparison[mode]["probability_threshold"] = limit
        if not test.probability.ge(limit).equals(test[mode + "_alert"]):
            raise ValueError("Recalibration changed decisions")
    return {
        "calibration": {
            "year": 2024, "method": "Platt scaling on logits", "coefficients": coef.tolist(),
            "raw": probability_metrics(test.logistic_score, test.negative),
            "calibrated": probability_metrics(test.probability, test.negative),
        },
        "beta": MODES, "train_hours": int(train.sum()), "calibration_hours": int(cal.sum()),
        "center": center.to_dict(), "scale": scale.to_dict(),
        "weights": dict(zip(["intercept", *features.columns, *hours.columns], w.tolist(), strict=True)),
    }


def backtest(rows):
    train = rows.loc[rows.market_year.le(2023)]
    calibration = rows.loc[rows.market_year.eq(2024)].copy()
    test = rows.loc[rows.market_year.eq(2025)].copy()
    calendar = train.groupby(["month", "hour"]).negative.mean()
    lag_fields = [f"lag_{x}_gw" for x in LAGS]

    def design(frame):
        return np.column_stack([np.ones(len(frame)), frame[lag_fields].to_numpy(dtype=float)])

    training = train.dropna(subset=lag_fields)
    weights = np.linalg.lstsq(design(training), training.observed_residual_gw.to_numpy(), rcond=None)[0]
    for sample in (calibration, test):
        sample["calendar_score"] = calendar.reindex(
            pd.MultiIndex.from_frame(sample[["month", "hour"]])
        ).to_numpy()
        sample["forecast_residual_gw"] = np.round(design(sample) @ weights, 9)
        sample["residual_score"] = -sample.forecast_residual_gw
        if not np.isfinite(sample[["calendar_score", "residual_score"]]).all().all():
            raise ValueError("Matched calendar and residual scores are incomplete")

    summary = {}
    for method in METHODS:
        field = f"{method}_score"
        threshold = choose_threshold(calibration[field], calibration.negative)
        test[f"{method}_alert"] = test[field].ge(threshold)
        summary[method] = measures(test[field], test.negative, threshold)

    logistic = logistic_replay(rows, test, summary)
    return test, {
        "version": 2, "logistic": logistic,
        "data_status": "synthetic", "training_years": [2022, 2023],
        "calibration_year": 2024, "test_year": 2025, "test_hours": len(test),
        "test_negative_hours": int(test.negative.sum()), "lags_utc_hours": list(LAGS),
        "decision_cutoff_local": "10:00 Europe/Berlin on the day before delivery",
        "residual_forecast_coefficients": [float(x) for x in weights],
        "residual_mae_gw": float((test.forecast_residual_gw - test.observed_residual_gw).abs().mean()),
        "comparison": summary,
    }


def main():
    from streamlit.testing.v1 import AppTest
    sys.path.insert(0, str(ROOT / "streamlit_app"))
    from data import RELEASE
    from early_warning import HOURS, SUMMARY, read_replay, MODES as labels

    market = ROOT / "data/local/fixture/history/smard.duckdb"
    output = ROOT / "data/demo/early-warning" / RELEASE
    inputs = read_market(market)
    rows, summary = backtest(inputs)
    inputs.loc[inputs.market_year == 2025, "negative"] ^= True
    flipped, _ = backtest(inputs)
    assert rows.probability.equals(flipped.probability)
    assert rows.probability.between(0, 1).all()
    rows = rows.drop(columns=["market_year", "month", "hour", "lag_48_gw", "lag_168_gw", "residual_score"])
    for field in ("start_utc", "decision_utc"):
        rows[field] = rows[field].astype(str)
    hours_path, summary_path = output / HOURS, output / SUMMARY
    if sys.argv[1:] == ["--write"]:
        output.mkdir(parents=True, exist_ok=True)
        csv = rows.to_csv(index=False, lineterminator="\n", float_format="%.10f")
        hours_path.write_bytes(gzip.compress(csv.encode(), mtime=0))
        summary["hours_sha256"] = hashlib.sha256(hours_path.read_bytes()).hexdigest()
        summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n")
    manifest, published = read_replay(summary_path, hours_path, hours_path.stat().st_mtime_ns)
    pd.testing.assert_frame_equal(rows.reset_index(drop=True), published, check_dtype=False,
                                  check_exact=False, atol=1e-8, rtol=1e-9)
    for rule, metrics in summary["comparison"].items():
        for key, value in metrics.items():
            assert isclose(value, manifest["comparison"][rule][key], abs_tol=1e-8), (rule, key)
    assert isclose(summary["residual_mae_gw"], manifest["residual_mae_gw"])
    cal = manifest["logistic"]["calibration"]
    assert cal["year"] == 2024 and cal["coefficients"][1] > 0
    for name, field in (("raw", "logistic_score"), ("calibrated", "probability")):
        for metric, value in probability_metrics(published[field], published.negative).items():
            assert isclose(cal[name][metric], value, abs_tol=1e-8), metric
    app = AppTest.from_file(str(ROOT / "streamlit_app/cloud.py"), default_timeout=45).run()
    app.segmented_control(key="section").set_value("Negative-price early warning").run()
    assert not app.error and not app.exception
    app.radio(key="warning_version").set_value("2.0 · Calibrated replay").run()
    assert not app.error and not app.exception
    assert any("Synthetic 2025" in notice.value for notice in app.info)
    assert manifest["version"] == 2 and manifest["test_year"] == 2025
    assert len(app.dataframe[0].value) == 5
    assert len(app.get("vega_lite_chart")) == 4 and len(app.get("download_button")) == 2
    assert set(labels) == set(MODES)
    for mode, label in labels.items():
        app.radio(key="warning_mode").set_value(label).run()
        assert not app.error and not app.exception
        stats = summary["comparison"][mode]
        assert [metric.value for metric in app.metric] == [
            f"{stats[key]:,}" for key in ("true_alerts", "false_alerts", "missed")
        ]
        assert label in app.dataframe[1].value
        assert published[mode + "_alert"].equals(published.logistic_score.ge(stats["threshold"]))
        assert any(f"{stats['probability_threshold']:.2%}" in cap.value for cap in app.caption)
        assert published[mode + "_alert"].equals(published.probability.ge(stats["probability_threshold"]))
        for dim, count in (("Month", 12), ("Hour", 24), ("Weekday", 7)):
            app.radio(key="warning_group").set_value(dim).run()
            assert not app.error and not app.exception
            groups = app.dataframe[2].value
            assert groups[dim].nunique() == count and groups.Hours.sum() == 8760
            assert groups.Negative.sum() == manifest["test_negative_hours"]
            assert groups["False alerts"].sum() == stats["false_alerts"]
            assert groups["Missed"].sum() == stats["missed"]
            assert groups["Correct alerts"].sum() == stats["true_alerts"]
    bands = app.dataframe[4].value.groupby("Estimate")
    assert bands.Hours.sum().tolist() == [8760, 8760]
    assert bands.Negative.sum().tolist() == [manifest["test_negative_hours"]] * 2
    for date, count in (("2025-03-30", 23), ("2025-10-26", 25)):
        app.selectbox(key="early_warning_date").set_value(date).run()
        assert not app.error and not app.exception
        assert len(app.dataframe[1].value) == count
    print("Verified synthetic 2025 replay, two baselines, three logistic modes and DST dates.")


if __name__ == "__main__":
    main()
