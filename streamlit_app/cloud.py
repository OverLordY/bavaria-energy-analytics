"""Community Cloud entrypoint backed by the checked-in synthetic marts."""

from importlib import reload
import os
from pathlib import Path
import runpy
import sys

import streamlit as st

APP_DIR = Path(__file__).resolve().parent
PRICE_MODULES = ("solar_weather", "driver_calendar", "price_drivers", "price_explorer")


@st.cache_resource(max_entries=1)
def refresh_price_modules(revisions):
    # A Git pull can rerun this script with earlier imports still in memory.
    for name, _ in revisions:
        if name in sys.modules:
            reload(sys.modules[name])


os.environ["BAVARIA_DATA_ROOT"] = str(APP_DIR.parent / "data" / "demo")
os.environ["BAVARIA_RELEASE"] = "2026-12-02"
refresh_price_modules(tuple((name, (APP_DIR / f"{name}.py").stat().st_mtime_ns) for name in PRICE_MODULES))
runpy.run_path(str(APP_DIR / "app.py"), run_name="__main__")
