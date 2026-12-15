"""Regenerate the public battery grid from synthetic inputs and check the Cloud route."""
import argparse
from pathlib import Path
import sys

import pandas as pd
from pandas.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "streamlit_app"
sys.path.insert(0, str(APP))

from battery_decision_lab import DEMO_FILE, YEAR, evaluate
from data import RELEASE


def check_page(expected):
    app = AppTest.from_file(str(APP / "cloud.py"), default_timeout=45).run()
    app.segmented_control(key="section").set_value("Battery Decision Lab").run()
    assert not app.exception and not app.error
    assert any("Synthetic 2025 demonstration" in notice.value for notice in app.info)
    assert len(app.get("vega_lite_chart")) == 1

    def check_capex(capacity, limit):
        row = expected.loc[(expected.capacity_mwh == capacity) & (expected.export_limit_mw == limit)].iloc[0]
        metrics = {m.label: m.value for m in app.metric}
        assert metrics["Break-even incremental CAPEX"] == f"€{row.break_even_capex_eur:,.0f}", metrics

    check_capex(4, 4)
    app.selectbox(key="decision_lab_export").set_value(2.0).run()
    assert not app.exception and not app.error
    check_capex(4, 2)
    app.selectbox(key="decision_lab_capacity").set_value(5).run()
    assert not app.exception and not app.error
    check_capex(5, 2)
    assert len(app.get("download_button")) == 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Replace the public grid with verified fixture results")
    options = parser.parse_args()
    fixture = ROOT / "data" / "local" / "fixture" / "bankability" / RELEASE
    published = ROOT / "data" / "demo" / "bankability" / RELEASE / DEMO_FILE
    expected, _, pv, prices = evaluate(fixture, YEAR, (), require_synthetic=True)
    assert sum(prices.values()) == sum(pv.values()) == 8760
    assert len(expected) == 56
    if options.write:
        expected.to_csv(published, index=False, float_format="%.6f", lineterminator="\n")
    assert_frame_equal(pd.read_csv(published), expected, check_dtype=False, atol=1e-6, rtol=0)
    check_page(expected)
    print("Battery Decision Lab: verified 56 synthetic 2025 scenarios and the public Streamlit route.")


if __name__ == "__main__":
    main()
