"""Community Cloud entrypoint backed by the checked-in synthetic marts."""

import os
from pathlib import Path
import runpy

APP_DIR = Path(__file__).resolve().parent
os.environ["BAVARIA_DATA_ROOT"] = str(APP_DIR.parent / "data" / "demo")
os.environ["BAVARIA_RELEASE"] = "2026-12-02"
runpy.run_path(str(APP_DIR / "app.py"), run_name="__main__")
