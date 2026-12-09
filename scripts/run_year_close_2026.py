"""Reconcile the 2026 close and prepare the quarterly baseline and annual draft."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from update_year_close import BERLIN, CLOSE, ROOT, read_json, require, verify_release

LOCAL = ROOT / "data/local"


def build(args, output, log, *, baseline=None, quarterly_only=False):
    command = [sys.executable, "-X", "utf8", str(ROOT / "scripts/update_year_close.py"), "build",
               "--release", args.release, "--output", str(output)]
    if args.synthetic:
        command.append("--synthetic")
    if quarterly_only:
        command.append("--quarterly-baseline-only")
        if not args.synthetic:
            command.append("--refresh-smard")
    elif not args.synthetic:
        command += ["--quarterly-baseline", str(baseline)]
        for flag, value in (("--pvgis", args.pvgis), ("--geo-dir", args.geo_dir),
                            ("--redispatch-dir", args.redispatch_dir)):
            if value:
                command += [flag, str(value.resolve())]
    with log.open("w", encoding="utf-8") as file:
        return subprocess.run(command, cwd=ROOT, stdout=file, stderr=subprocess.STDOUT, check=False).returncode


def checked(args, output, log, *, baseline=None, quarterly_only=False):
    result = {"release": str(output), "scope": "quarterly_baseline" if quarterly_only else "full"}
    if not output.exists():
        if build(args, output, log, baseline=baseline, quarterly_only=quarterly_only) and not output.is_dir():
            return {**result, "status": "retry_needed", "log": str(log)}
        result["built"] = True
    try:
        manifest = verify_release(output, "synthetic" if args.synthetic else "historical")
        require(manifest.get("release_scope", "full") == result["scope"], "Unexpected annual release scope")
        return {**result, "status": "ready", "draft": str(output / "findings_2025_2026.md")}
    except (OSError, ValueError, KeyError) as error:
        return {**result, "status": "invalid_release", "detail": str(error)}


def reconcile(args):
    today = args.as_of or datetime.now(BERLIN).date()
    root = args.output_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    state = root / "automation_status.json"
    previous = read_json(state) if state.exists() else {}
    baseline = root / f"{args.release}-quarterly"
    full = root / args.release
    if today < CLOSE:
        market_result = annual_result = {"status": "open"}
    else:
        market_result = checked(args, baseline, root / "quarterly-baseline.log", quarterly_only=True)
        annual_result = (checked(args, full, root / "annual-close.log", baseline=baseline)
                         if market_result["status"] == "ready" else {"status": "waiting_for_baseline"})
    status = {
        "data_status": "synthetic" if args.synthetic else "historical",
        "as_of": str(today), "time_zone": "Europe/Berlin",
        "quarterly_baseline": market_result, "annual_release": annual_result,
        "complete": market_result["status"] == annual_result["status"] == "ready",
    }
    status["changed"] = [section for section in ("quarterly_baseline", "annual_release")
                         if status[section]["status"] != "open"
                         and status[section]["status"] != previous.get(section, {}).get("status")]
    payload = json.dumps(status, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=root, delete=False) as file:
        temporary = Path(file.name)
        file.write(payload)
    try:
        temporary.replace(state)
    finally:
        temporary.unlink(missing_ok=True)
    print(payload, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", default="2027-01-04", help="Stable ISO release ID reused on retries")
    parser.add_argument("--output-root", type=Path, help="Override the local parent directory for releases and status")
    parser.add_argument("--pvgis", type=Path)
    parser.add_argument("--geo-dir", type=Path)
    parser.add_argument("--redispatch-dir", type=Path)
    parser.add_argument("--synthetic", action="store_true", help="Offline rehearsal")
    parser.add_argument("--as-of", type=date.fromisoformat, help="Pretend date in Europe/Berlin for an offline rehearsal")
    args = parser.parse_args()
    release = date.fromisoformat(args.release)
    if release < CLOSE or release.isoformat() != args.release:
        parser.error("--release must be an ISO date on or after 2027-01-01")
    if args.as_of and not args.synthetic:
        parser.error("--as-of applies only to synthetic rehearsals")
    if not args.output_root:
        args.output_root = LOCAL / ("year-close-automation-rehearsal" if args.synthetic else "year-close")
    reconcile(args)
