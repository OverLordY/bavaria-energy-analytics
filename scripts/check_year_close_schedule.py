"""Rehearse the annual scheduler and verify both synthetic release scopes."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from update_year_close import ROOT, digest, read_csv, read_json, verify_release

sys.path.insert(0, str(ROOT / "ingestion"))
from add_power_bi_annual import FINDINGS, MARKET, export_snapshot, select_annual
from observed_smard import PUBLISHED, SNAPSHOT
from run_year_close_2026 import observed_smard_snapshot

RELEASES = ("quarterly_baseline", "annual_release")
SECTIONS = ("quarterly_baseline", "observed_smard", "annual_release", "power_bi")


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


def check_smard_december(base, output, state, annual_export):
    assert state["status"] == "ready" and state["months"] == 12 and state["through"] == "2026-12-31"
    path = Path(state["snapshot"])
    assert path == output / "powerbi" / SNAPSHOT
    snapshot = read_json(path)
    assert snapshot["data_status"] == state["data_status"] == "synthetic"
    assert [row["month_order"] for row in snapshot["rows"]] == list(range(1, 13))
    annual_data = {(str(row["year"]), row["month_order"]): (row["priced_hours"], row["negative_hours"])
                   for row in read_json(annual_export)["rows"] if row["row_type"] == "month"}
    for row in snapshot["rows"]:
        for year in ("2025", "2026"):
            assert (row["expected_hours"], row[f"negative_{year}"]) == annual_data[year, row["month_order"]]
        assert all(row[field] is None for field in ("direct_2025", "direct_2026", "recovered_2026", "verified_2026"))
    assert snapshot["rows"][-1]["expected_hours"] == 744
    assert "recovery_note" not in snapshot

    with TemporaryDirectory(prefix="incomplete-smard-", dir=output) as test_dir:
        test = Path(test_dir)
        version = state["release"]
        bi = test / "baseline" / "bi" / version
        bi.mkdir(parents=True)
        prices = bi / "day_ahead_intervals.csv"
        original = base / "bi" / version / prices.name
        omitted = False
        berlin = ZoneInfo("Europe/Berlin")
        with original.open(encoding="utf-8", newline="") as source, prices.open("w", encoding="utf-8", newline="") as target:
            reader = csv.DictReader(source)
            writer = csv.DictWriter(target, reader.fieldnames)
            writer.writeheader()
            for row in reader:
                start = datetime.fromisoformat(row["start_utc"]).replace(tzinfo=timezone.utc).astimezone(berlin)
                if not omitted and row["resolution_minutes"] == "60" and (start.year, start.month) == (2026, 12):
                    omitted = True
                    continue
                writer.writerow(row)
        assert omitted
        metadata = read_json(original.with_name("bi_manifest.json"))
        # Recompute the file hash so the hourly validation catches the omission.
        metadata["sha256"][prices.name] = digest(prices)
        prices.with_name("bi_manifest.json").write_text(json.dumps(metadata), encoding="utf-8")
        previous = test / "powerbi" / SNAPSHOT
        previous.parent.mkdir()
        shutil.copyfile(PUBLISHED, previous)
        previous_bytes = previous.read_bytes()
        args = SimpleNamespace(synthetic=True, release=version)
        without_baseline = observed_smard_snapshot(args, test, test / "baseline", {"status": "retry_needed"})
        assert without_baseline["status"] == "waiting_for_baseline"
        rejected = observed_smard_snapshot(args, test, test / "baseline", {"status": "ready"})
        assert rejected["status"] == "retry_needed" and "2026-12" in rejected["detail"]
        assert previous.read_bytes() == previous_bytes
        prior = read_json(previous)
        assert len(prior["rows"]) == 11 and "Fraunhofer Energy-Charts" in prior["recovery_note"]
    print("SMARD December verified: 744 delivery hours in both years. An incomplete month preserved all eleven previous months and the Fraunhofer note.")
    return path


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
    observed = check_smard_december(base, output, after["observed_smard"], export)
    observed_hash = digest(observed)
    check_power_bi_baseline(base, output)

    repeat = reconcile(output, "2027-01-11")
    assert repeat["complete"] and repeat["changed"] == []
    assert all(not repeat[section].get("built") for section in SECTIONS)
    assert [digest(file) for file in manifests] == hashes
    assert not repeat["power_bi"]["updated"] and digest(export) == export_hash
    assert not repeat["observed_smard"]["updated"] and digest(observed) == observed_hash
    from battery_decision_lab import evaluate
    from check_warning_v4 import build
    version = annual["release"]
    lab, *_ = evaluate(full / "bankability" / version, 2026, (version,), require_synthetic=True)
    assert len(lab) == 56
    hours = build(ROOT, holdout=True, annual=(full, version))
    assert len(hours) == 8760 and hours.forecast_gw.notna().sum() == 8664
    assert not repeat["reporting_ready"] and repeat["regional_data"]["status"] == "not_applicable"
    for module, name in [("bankability", "annual_comparison.csv"), ("procurement", "daily_comparison.csv"),
                         ("bi", "installed_capacity.csv")]:
        file = full / module / version / name
        original = file.read_bytes()
        try:
            file.write_bytes(original[:-1])
            selected, errors = select_annual(None, annual_root=full)
            assert not selected and errors and name in errors[0], errors
        finally:
            file.write_bytes(original)
    verify_release(full, "synthetic")
    print("Power BI export verified: 16 annual metrics, 24 monthly points, complete hourly coverage and zero negative-price counts.")
    print("Synthetic 2026 quarterly baseline and full annual release verified, with identical market and Forchheim data.")
    print("The annual runner skipped the open year and preserved both releases on repeat.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    check_schedule(args.output.resolve())
