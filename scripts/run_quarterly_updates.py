"""Reconcile closed 2027 quarters and prepare reviewable local releases."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from update_quarter import quarter_bounds
from update_year_close import BERLIN, EXPECTED, ROOT, digest, read_json
from smard import midnight

LOCAL = ROOT / "data/local"


def baseline_candidate(path, synthetic):
    status = "synthetic" if synthetic else "historical"
    from update_year_close import verify_release
    manifest = verify_release(path, status)
    if (manifest["data_status"] != status or manifest["market_intervals"] != EXPECTED
            or manifest["hourly_extensions_through"] != "2026-12-31"):
        raise ValueError(f"{path.name} is not a complete {status} 2026 baseline")
    return path


def find_baseline(explicit, synthetic):
    if explicit:
        return baseline_candidate(explicit.resolve(), synthetic)
    if synthetic:
        return None
    for path in sorted((LOCAL / "year-close").glob("*/year_close_manifest.json"), reverse=True):
        manifest = read_json(path)
        if manifest["data_status"] == "historical":
            return baseline_candidate(path.parent, synthetic=False)
    return None


def validate_release(output, quarter, synthetic):
    manifest = read_json(output / "quarter_manifest.json")
    status = "synthetic" if synthetic else "historical"
    prior_start, prior_end = quarter_bounds(2026, quarter)
    start, end = quarter_bounds(2027, quarter)
    expected = {str(year): int((midnight(day_end) - midnight(day_start)).total_seconds() // 3600)
                for year, day_start, day_end in ((2026, prior_start, prior_end), (2027, start, end))}
    if (manifest["quarter"] != quarter or manifest["data_status"] != status
            or (manifest["baseline_from"], manifest["baseline_to_exclusive"]) != (str(prior_start), str(prior_end))
            or (manifest["from"], manifest["to_exclusive"]) != (str(start), str(end))
            or manifest["matched_driver_hours"] != expected):
        raise ValueError(f"{output.name} has an unexpected comparison window or coverage")
    required = ("quarter_findings.md", "weather/forchheim_ghi_hourly.csv",
                "price-drivers/price_driver_hours.parquet", "price-drivers/price_driver_month_hour.parquet")
    hashes = manifest["sha256"]
    if not all(name in hashes for name in required) or hashes["quarter_findings.md"] != manifest["draft_sha256"]:
        raise ValueError(f"{output.name} is missing checked review artifacts")
    for name, checksum in hashes.items():
        if digest(output / name) != checksum:
            raise ValueError(f"{output.name} failed its checksum for {name}")
    return {"draft": str(output / "quarter_findings.md"), "matched_hours": expected}


def attempt_build(baseline, output, quarter, synthetic, logs):
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / f"{output.name}.log"
    command = [sys.executable, "-X", "utf8", str(ROOT / "scripts/update_quarter.py"), "build",
               "--quarter", str(quarter), "--baseline", str(baseline), "--output", str(output)]
    if synthetic:
        command.append("--synthetic")
    with log.open("w", encoding="utf-8") as file:
        result = subprocess.run(command, cwd=ROOT, stdout=file, stderr=subprocess.STDOUT, check=False)
    return result.returncode, log


def checked_quarter(quarter, as_of, root, baseline, baseline_error, synthetic):
    _, end = quarter_bounds(2027, quarter)
    result = {"quarter": f"2027-Q{quarter}", "closes": str(end)}
    if as_of < end:
        return {**result, "status": "open"}
    output = root / result["quarter"]
    if not output.exists():
        if not baseline:
            return {**result, "status": "waiting_for_baseline", "detail": baseline_error}
        code, log = attempt_build(baseline, output, quarter, synthetic, root / "logs")
        if code and not output.is_dir():
            return {**result, "status": "retry_needed", "log": str(log)}
        result["built"] = code == 0
    try:
        return {**result, "status": "ready", **validate_release(output, quarter, synthetic)}
    except (OSError, ValueError, KeyError) as error:
        return {**result, "status": "invalid_release", "detail": str(error)}


def reconcile(args):
    as_of = args.as_of or datetime.now(BERLIN).date()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    state = root / "automation_status.json"
    old = read_json(state) if state.exists() else {}
    before = {row["quarter"]: row["status"] for row in old.get("quarters", [])}
    try:
        baseline = find_baseline(args.baseline, args.synthetic)
        baseline_error = "No complete 2026 annual release found."
    except (OSError, ValueError, KeyError) as error:
        baseline = None
        baseline_error = str(error)
    quarters = [checked_quarter(quarter, as_of, root, baseline, baseline_error, args.synthetic)
                for quarter in (1, 2, 3, 4)]
    status = {
        "data_status": "synthetic" if args.synthetic else "historical",
        "as_of": str(as_of), "time_zone": "Europe/Berlin",
        "baseline": str(baseline) if baseline else None,
        "quarters": quarters,
        "changed": [row["quarter"] for row in quarters
                    if row["status"] != "open" and row["status"] != before.get(row["quarter"])],
        "complete": all(row["status"] == "ready" for row in quarters),
    }
    payload = json.dumps(status, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=root, delete=False) as file:
        temporary = Path(file.name)
        file.write(payload)
    try:
        temporary.replace(state)
    finally:
        temporary.unlink(missing_ok=True)
    print(payload, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Override the locally discovered 2026 annual release")
    parser.add_argument("--output", type=Path, help="Directory containing quarterly releases and run status")
    parser.add_argument("--synthetic", action="store_true", help="Run an offline rehearsal")
    parser.add_argument("--as-of", type=date.fromisoformat, help="Pretend date in Europe/Berlin for an offline rehearsal")
    args = parser.parse_args()
    if args.as_of and not args.synthetic:
        parser.error("--as-of applies only to synthetic rehearsals")
    if args.synthetic and not args.baseline:
        parser.error("Provide a synthetic annual release with --baseline")
    if not args.output:
        args.output = LOCAL / ("quarterly-rehearsal" if args.synthetic else "quarterly")
    reconcile(args)


if __name__ == "__main__":
    main()
