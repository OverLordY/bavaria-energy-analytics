"""Rehearse the annual scheduler and verify both synthetic release scopes."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

from update_year_close import ROOT, digest, read_csv, read_json, verify_release

sys.path.insert(0, str(ROOT / "ingestion"))
from add_power_bi_annual import FINDINGS, MARKET, export_snapshot, select_annual

RELEASES = ("quarterly_baseline", "annual_release")
SECTIONS = (*RELEASES, "power_bi")


def reconcile(output, as_of):
    command = [sys.executable, "-X", "utf8", str(ROOT / "scripts/run_year_close_2026.py"),
               "--synthetic", "--output-root", str(output), "--as-of", as_of]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", check=False)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    state = json.loads(result.stdout)
    for section in SECTIONS:
        row = state[section]
        if row["status"] not in {"ready", "open"}:
            log = Path(row["log"]).read_text(encoding="utf-8") if "log" in row else row.get("detail", "")
            raise RuntimeError(f"{section} {row['status']}\n{log}")
    assert state["data_status"] == "synthetic" and state["as_of"] == as_of
    return state


def check_power_bi(full, output, state, manifest):
    path = Path(state["snapshot"])
    assert state["updated"] and state["scope"] == "full"
    assert path == output / "powerbi/annual_release.json"
    snapshot = read_json(path)
    version = manifest["release"]
    assert snapshot["release"] == state["release"] == version
    assert snapshot["data_status"] == state["data_status"] == "synthetic"
    assert snapshot["release_scope"] == "full"
    assert snapshot["streamlit_source_sha256"] == {
        name: digest(full / name) for name in (FINDINGS, MARKET, f"bi/{version}/bi_manifest.json")
    }
    metrics = {row["metric"]: (row["value_2025"], row["value_2026"])
               for row in snapshot["rows"] if row["row_type"] == "metric"}
    assert len(metrics) == 16 and metrics["Negative-price hours, hourly series"] == (51, 42)
    rows = [row for row in snapshot["rows"] if row["row_type"] == "month"]
    pricing = {(row["year"], row["month_order"]): (row["priced_hours"], row["negative_hours"]) for row in rows}
    assert len(rows) == len(pricing) == 24

    # Count the raw priced delivery hours separately, using the Berlin calendar and DST.
    priced, negative, starts = Counter(), Counter(), set()
    berlin = ZoneInfo("Europe/Berlin")
    for row in read_csv(full / "bi" / version / "day_ahead_intervals.csv"):
        if row["resolution_minutes"] != "60" or not row["price_eur_mwh"]:
            continue
        start = datetime.fromisoformat(row["start_utc"]).replace(tzinfo=timezone.utc)
        delivery = start.astimezone(berlin)
        if delivery.year in (2025, 2026):
            assert start not in starts
            starts.add(start)
            month = str(delivery.year), delivery.month
            priced[month] += 1
            negative[month] += Decimal(row["price_eur_mwh"]) < 0
    assert pricing == {month: (hours, negative[month]) for month, hours in priced.items()}
    for month, hours in ((1, 744), (2, 672), (3, 743), (11, 720)):
        assert pricing["2026", month] == (hours, 0)
    return path


def check_power_bi_baseline(base, output):
    selected, errors = select_annual(None, annual_root=base, data_status="synthetic")
    assert selected and not errors
    snapshot, _ = export_snapshot(selected, output / "powerbi-baseline-check")
    assert snapshot["release_scope"] == "quarterly_baseline"
    assert sum(row["row_type"] == "metric" for row in snapshot["rows"]) == 5
    assert sum(row["row_type"] == "month" for row in snapshot["rows"]) == 24
    assert "financial scenarios pending" in snapshot["rows"][0]["release_label"]


def check_schedule(output):
    assert not output.exists(), f"Use an empty rehearsal output: {output}"
    before = reconcile(output, "2026-12-31")
    assert not before["complete"] and before["changed"] == []
    assert all(before[section]["status"] == "open" for section in SECTIONS)
    assert list(output.iterdir()) == [output / "automation_status.json"]

    after = reconcile(output, "2027-01-04")
    assert after["complete"] and after["changed"] == list(SECTIONS)
    base, full = [Path(after[section]["release"]) for section in RELEASES]
    baseline = verify_release(base, "synthetic")
    annual = verify_release(full, "synthetic")
    assert baseline["release_scope"] == "quarterly_baseline"
    assert annual["release_scope"] == "full"
    assert not (base / "bankability").exists() and not (base / "procurement").exists()
    for manifest in (baseline, annual):
        assert manifest["forchheim_weather_hours"] == manifest["price_driver_hours"] == {"2025": 8760, "2026": 8760}
    for artifact in ("bi/{}/day_ahead_intervals.csv", "weather/{}/forchheim_ghi_hourly.csv"):
        assert baseline["sha256"][artifact.format(baseline["release"])] == annual["sha256"][artifact.format(annual["release"])]
    for directory in (base, full):
        draft = (directory / "findings_2025_2026.md").read_text(encoding="utf-8")
        assert "2026 full-year results vs 2025" in draft and "Synthetic rehearsal" in draft
    manifests = [folder / "year_close_manifest.json" for folder in (base, full)]
    hashes = [digest(file) for file in manifests]
    export = check_power_bi(full, output, after["power_bi"], annual)
    export_hash = digest(export)
    check_power_bi_baseline(base, output)

    repeat = reconcile(output, "2027-01-11")
    assert repeat["complete"] and repeat["changed"] == []
    assert all(not repeat[section].get("built") for section in SECTIONS)
    assert [digest(file) for file in manifests] == hashes
    assert not repeat["power_bi"]["updated"] and digest(export) == export_hash
    print("Power BI export verified: 16 annual metrics, 24 monthly points, complete hourly coverage and zero negative-price counts.")
    print("Synthetic 2026 quarterly baseline and full annual release verified, with identical market and Forchheim data.")
    print("The annual runner skipped the open year and preserved both releases on repeat.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    check_schedule(args.output.resolve())
