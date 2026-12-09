"""Rehearse the annual scheduler and verify both synthetic release scopes."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from update_year_close import ROOT, digest, verify_release

SECTIONS = ("quarterly_baseline", "annual_release")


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


def check_schedule(output):
    assert not output.exists(), f"Use an empty rehearsal output: {output}"
    before = reconcile(output, "2026-12-31")
    assert not before["complete"] and before["changed"] == []
    assert all(before[section]["status"] == "open" for section in SECTIONS)
    assert list(output.iterdir()) == [output / "automation_status.json"]

    after = reconcile(output, "2027-01-04")
    assert after["complete"] and after["changed"] == list(SECTIONS)
    base, full = [Path(after[section]["release"]) for section in SECTIONS]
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

    repeat = reconcile(output, "2027-01-11")
    assert repeat["complete"] and repeat["changed"] == []
    assert all(not repeat[section].get("built") for section in SECTIONS)
    assert [digest(file) for file in manifests] == hashes
    print("Synthetic 2026 quarterly baseline and full annual release verified, with identical market and Forchheim data.")
    print("The annual runner skipped the open year and preserved both releases on repeat.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    check_schedule(args.output.resolve())
