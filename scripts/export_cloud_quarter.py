"""Export the small, synthetic quarterly dataset used by Community Cloud."""

import argparse
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "streamlit_app"))
from data import (
    QUARTER_CALENDAR as CALENDAR, QUARTER_DAILY as DAILY, QUARTER_DRIVERS as DRIVERS,
    QUARTER_HOURS as HOURS, QUARTER_MANIFEST as MANIFEST, checked_quarter_artifact as checked,
    quarterly_daily, read_json,
)

sys.path.insert(0, str(ROOT / "ingestion"))
from export_bi_marts import sha


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")


def export(source, output):
    manifest = read_json(source / MANIFEST)
    if manifest["data_status"] != "synthetic":
        raise ValueError("Community Cloud requires a synthetic quarterly release.")
    hashes = manifest["sha256"]
    drivers = read_json(checked(source, DRIVERS, hashes))
    if drivers["data_status"] != "synthetic":
        raise ValueError("Price drivers must be synthetic.")
    hours = pd.read_csv(checked(source, HOURS, hashes), parse_dates=["delivery_date"])
    calendar = checked(source, CALENDAR, hashes)
    destination = output / f"2027-Q{manifest['quarter']}"
    (destination / "price-drivers").mkdir(parents=True, exist_ok=True)
    daily = quarterly_daily(hours)
    daily.to_csv(destination / DAILY, index=False, date_format="%Y-%m-%d", float_format="%.8f", lineterminator="\n")
    (destination / CALENDAR).write_bytes(calendar.read_bytes())
    view_hashes = {path: sha(destination / path) for path in (DAILY, CALENDAR)}
    write_json(destination / DRIVERS, {
        "data_status": "synthetic",
        "coverage": drivers["coverage"],
        "sha256": {Path(path).name: value for path, value in view_hashes.items()},
    })
    fields = ("data_status", "quarter", "from", "to_exclusive", "baseline_from", "baseline_to_exclusive",
              "time_zone", "matched_driver_hours")
    write_json(destination / MANIFEST, {
        **{field: manifest[field] for field in fields},
        "sha256": {**view_hashes, DRIVERS: sha(destination / DRIVERS)},
    })
    print(f"Exported {len(daily)} synthetic daily rows and the month-hour comparison to {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Verified synthetic quarter release")
    parser.add_argument("--output", type=Path, default=ROOT / "data/demo/quarterly")
    options = parser.parse_args()
    try:
        export(options.source, options.output)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Quarterly demo export stopped: {error}\n")
