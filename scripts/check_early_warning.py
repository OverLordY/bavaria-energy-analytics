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

    return test, {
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
    from early_warning import HOURS, SUMMARY, read_replay

    market = ROOT / "data/local/fixture/history/smard.duckdb"
    output = ROOT / "data/demo/early-warning" / RELEASE
    rows, summary = backtest(read_market(market))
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
    app = AppTest.from_file(str(ROOT / "streamlit_app/cloud.py"), default_timeout=45).run()
    app.segmented_control(key="section").set_value("Negative-price early warning").run()
    assert not app.error and not app.exception
    assert any("Synthetic 2025" in notice.value for notice in app.info)
    assert app.metric[0].value == "8,760 h"
    assert len(app.get("vega_lite_chart")) == len(app.get("download_button")) == 1
    for date, count in (("2025-03-30", 23), ("2025-10-26", 25)):
        app.selectbox(key="early_warning_date").set_value(date).run()
        assert not app.error and not app.exception
        assert len(app.dataframe[-1].value) == count
    print("Verified synthetic 2025 replay, both rules and DST dates.")


if __name__ == "__main__":
    main()
