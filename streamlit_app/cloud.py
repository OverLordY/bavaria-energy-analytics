"""Community Cloud entrypoint backed by synthetic marts and published historical summaries."""

from importlib import reload
import os
from pathlib import Path
import runpy
import sys

import streamlit as st

APP_DIR = Path(__file__).resolve().parent
APP_MODULES = ("data", "solar_weather", "driver_calendar", "price_drivers", "price_explorer",
               "quarterly_updates", "observed_month_comparison", "annual_comparison", "battery_decision_lab",
               "early_warning", "warning_v3", "warning_v4", "warning_holdout_view")


@st.cache_resource(max_entries=1)
def refresh_modules(revisions):
    # A Git pull can rerun this script with earlier imports still in memory.
    for name, _ in revisions:
        if name in sys.modules:
            reload(sys.modules[name])


os.environ["BAVARIA_DATA_ROOT"] = str(APP_DIR.parent / "data" / "demo")
os.environ["BAVARIA_RELEASE"] = "2026-12-02"
os.environ["BAVARIA_QUARTER_ROOT"] = str(APP_DIR.parent / "data/demo/quarterly/2027-Q1")
os.environ["BAVARIA_ANNUAL_ROOT"] = str(APP_DIR.parent / "data/demo/annual/2026-vs-2025")
os.environ["BAVARIA_OBSERVED_SNAPSHOT"] = str(APP_DIR.parent / "data/demo/observed/2026-vs-2025/monthly_summary.json")
refresh_modules(tuple((name, (APP_DIR / f"{name}.py").stat().st_mtime_ns) for name in APP_MODULES))
runpy.run_path(str(APP_DIR / "app.py"), run_name="__main__")
