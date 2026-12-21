"""Reconcile the 2026 close and prepare the quarterly baseline and annual draft."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from update_year_close import BERLIN, CLOSE, ROOT, read_json, require, verify_release

sys.path.insert(0, str(ROOT / "ingestion"))
from add_power_bi_annual import DATA_FOLDER, SNAPSHOT, export_snapshot, select_annual
from observed_smard import PUBLISHED, SNAPSHOT as OBSERVED_SNAPSHOT, compare, save_snapshot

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
            error = log.read_text(encoding="utf-8", errors="replace")
            dependency = "PVGIS" if "pvgis" in error.lower() else "see_log"
            return {**result, "status": "retry_needed", "log": str(log), "dependency": dependency}
        result["built"] = True
    try:
        manifest = verify_release(output, "synthetic" if args.synthetic else "historical")
        require(manifest["release"] == args.release, "Release ID mismatch")
        require(manifest.get("release_scope", "full") == result["scope"], "Unexpected annual release scope")
        return {**result, "status": "ready", "draft": str(output / "findings_2025_2026.md")}
    except (OSError, ValueError, KeyError) as error:
        return {**result, "status": "invalid_release", "detail": str(error)}


def power_bi_snapshot(args, root):
    status = "synthetic" if args.synthetic else "historical"
    output = root / "powerbi" if args.synthetic else DATA_FOLDER
    try:
        # A rehearsal uses only its own releases and never replaces the live snapshot.
        local = None if args.synthetic else LOCAL
        selected, errors = select_annual(local, release_roots=(root,), data_status=status)
        if selected is None:
            return {"status": "waiting_for_release", "detail": errors[0] if errors else "No verified release"}
        require(selected[1]["release"] == args.release, "Different Power BI release selected")
        snapshot, changed = export_snapshot(selected, output)
        return {"status": "ready", "release": selected[1]["release"], "scope": snapshot["release_scope"],
                "data_status": snapshot["data_status"], "snapshot": str(output / SNAPSHOT),
                "updated": changed}
    except (OSError, ValueError, KeyError) as error:
        return {"status": "retry_needed", "detail": str(error)}


def observed_smard_snapshot(args, root, baseline, market_result):
    output = root / "powerbi" if args.synthetic else DATA_FOLDER
    destination = output / OBSERVED_SNAPSHOT
    if market_result["status"] != "ready":
        return {"status": "waiting_for_baseline", "snapshot": str(destination)}
    try:
        snapshot = compare(baseline / "bi" / args.release, baseline / "history/source_csv", 12,
                           destination if destination.is_file() else PUBLISHED, synthetic=args.synthetic)
        snapshot["release"] = args.release
        changed = save_snapshot(destination, snapshot)
        return {"status": "ready", "release": args.release, "months": len(snapshot["rows"]),
                "through": snapshot["through"], "data_status": snapshot["data_status"],
                "snapshot": str(destination), "updated": changed}
    except (OSError, ValueError, KeyError) as error:
        return {"status": "retry_needed", "snapshot": str(destination), "detail": str(error)}


def freshness(manifest, directory):
    import calendar
    from update_year_close import read_csv
    from collections import Counter
    dates = {}
    pending = []
    for key in ("mastr_snapshot", "redispatch_operator_through", "redispatch_summaries_through"):
        value = manifest.get(key)
        dates[key] = value
        try:
            month = key.endswith("summaries_through")
            parsed = date.fromisoformat(value + "-01" if month else value)
            if parsed < date(2026, 12, 1 if month else 31):
                pending.append(key)
        except (ValueError, TypeError):
            pending.append(key)
    months = {f"{y}-{m:02d}-01": calendar.monthrange(y,m)[1] for y in range(2024,2027) for m in range(1,13)}
    tso = Counter(row["month_start"] for row in read_csv(directory/"tso_coverage.csv")
                  if row["source_status"] == "source_csv" and row["calendar_window"] == "whole_month"
                  and row["requested_days"] == str(months.get(row["month_start"])))
    pv = Counter(row["month_start"] for row in read_csv(directory/"bavaria_pv_redispatch.csv")
                 if row["pv_reduction_gwh"].strip())
    for name, counts in [("TSO", tso), ("SMARD-PV", pv)]:
        pending.extend(f"{name} {month[:7]}" for month in months if counts[month] != 1)
    return dict(status="partial" if pending else "ready", dates=dates, pending=pending)


def update_regions(args, root, today, previous):
    from contextlib import redirect_stdout, redirect_stderr
    from regional_refresh import refresh
    last = previous.get("regional_refresh", {}).get("sources", {})
    paths = {k:Path(v["path"]) for k,v in last.items() if v.get("status")=="ready"}
    explicit = {"geo":args.geo_dir, "redispatch":args.redispatch_dir}
    # Reuse the earliest verified post-close inventory across weekly retries.
    if not args.geo_dir and "geo" in paths and not getattr(args,"reissue",None):
        explicit["geo"] = paths["geo"]
    work = root / "regional" / str(today)
    with (root / "regional-refresh.log").open("a",encoding="utf8") as log:
        with redirect_stdout(log), redirect_stderr(log):
            report = refresh(work, today, explicit=explicit, previous=paths)
    if report["status"] != "retry_needed":
        args.geo_dir = Path(report["sources"]["geo"]["path"])
        args.redispatch_dir = Path(report["sources"]["redispatch"]["path"])
    return report


def reconcile(args):
    today = args.as_of or datetime.now(BERLIN).date()
    root = args.output_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    state = root / "automation_status.json"
    previous = read_json(state) if state.exists() else {}
    require(not previous or previous["data_status"] == ("synthetic" if args.synthetic else "historical"),
            "Cannot mix rehearsal and live status")
    regional = previous.get("regional_refresh", {"status":"pending"})
    if args.synthetic:
        regional = {"status":"not_applicable"}
    elif today >= CLOSE and (not (root/args.release).exists() or not previous.get("reporting_ready")):
        try:
            regional = update_regions(args,root,today,previous)
        except Exception as error:
            regional = {"status":"retry_needed","reason":str(error)[:600]}
        # A completed archive stays immutable. Start a new pair only when
        # more matched months are available and no ID was explicitly requested.
        if (regional["status"] in ("partial","ready") and (root/args.release).is_dir()
                and getattr(args,"auto_id",False) and today.isoformat() > args.release):
            try:
                prior = verify_release(root/args.release, "historical")
            except (OSError, KeyError, ValueError, TypeError):
                prior = {"redispatch_summaries_through":"9999-12"}
            cutoff = prior.get("redispatch_summaries_through") or ""
            rd = regional["sources"]["redispatch"]
            old_gaps = set(previous.get("regional_data", {}).get("pending", []))
            filled = any((key.startswith("SMARD-PV ") and key[9:] not in rd["missing_months"])
                         or (key.startswith("TSO ") and key[4:] not in rd["incomplete_tso"])
                         for key in old_gaps)
            if rd["smard_through"] > cutoff or (filled and rd["smard_through"] == cutoff):
                args.release = today.isoformat()
    baseline = root / f"{args.release}-quarterly"
    full = root / args.release
    if today < CLOSE:
        market_result = annual_result = power_bi = observed_smard = {"status": "open"}
    else:
        market_result = checked(args, baseline, root / "quarterly-baseline.log", quarterly_only=True)
        if market_result["status"] != "ready":
            annual_result = {"status":"waiting_for_baseline"}
        elif regional["status"]=="retry_needed" and not full.exists():
            annual_result = {"status":"retry_needed","dependency":"regional","log":str(root/"regional-refresh.log")}
        else:
            annual_result = checked(args, full, root / "annual-close.log", baseline=baseline)
        observed_smard = (observed_smard_snapshot(args, root, baseline, market_result)
                          if annual_result["status"] != "invalid_release" else {"status": "blocked"})
        power_bi = (power_bi_snapshot(args, root) if observed_smard["status"] == "ready"
                    and annual_result["status"] != "invalid_release" else {"status": "blocked"})
    status = {
        "data_status": "synthetic" if args.synthetic else "historical",
        "as_of": str(today), "time_zone": "Europe/Berlin",
        "quarterly_baseline": market_result, "annual_release": annual_result,
        "observed_smard": observed_smard,
        "power_bi": power_bi,
        "complete": (market_result["status"] == annual_result["status"] == power_bi["status"] == "ready"
                     and observed_smard["status"] == "ready"
                     and power_bi.get("scope") == "full" and power_bi["release"] == args.release),
    }
    geo = {"status": "not_applicable" if args.synthetic else "pending"}
    if not args.synthetic and annual_result["status"] == "ready":
        geo = freshness(read_json(full / "year_close_manifest.json"), full / "bi" / args.release)
    status["regional_refresh"] = regional
    status["regional_data"] = geo
    status["reporting_ready"] = status["complete"] and geo["status"] == "ready" and regional["status"] == "ready"
    status["changed"] = [section for section in ("quarterly_baseline", "observed_smard", "annual_release", "power_bi")
                         if status[section]["status"] != "open"
                         and (status[section]["status"] != previous.get(section, {}).get("status")
                              or status[section].get("release") != previous.get(section, {}).get("release")
                              or status[section].get("updated"))]
    if not args.synthetic and regional != previous.get("regional_refresh") and today >= CLOSE:
        status["changed"].append("regional_refresh")
    payload = json.dumps(status, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=root, delete=False) as file:
        temporary = Path(file.name)
        file.write(payload)
    try:
        import time
        for attempt in range(6):
            try:
                temporary.replace(state)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(.15 * 2**attempt)
    finally:
        temporary.unlink(missing_ok=True)
    print(payload, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reissue", type=date.fromisoformat)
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
    import re
    root = args.output_root.resolve()
    if args.synthetic and root.is_relative_to((LOCAL / "year-close").resolve()):
        parser.error("Use an isolated rehearsal directory")
    existing = sorted(p.name[:10] for p in root.glob("*") if p.is_dir() and p.name[:10] >= CLOSE.isoformat()
                      and re.fullmatch(r"20[2-9][0-9]-\d{2}-\d{2}(?:-quarterly)?", p.name))
    args.auto_id = not args.reissue and not any(x == "--release" or x.startswith("--release=") for x in sys.argv)
    if args.reissue:
        if not existing or args.reissue.isoformat() <= existing[-1] or args.reissue > (args.as_of or datetime.now(BERLIN).date()):
            parser.error("Reissue requires a newer, non-future date and an existing archive")
        args.release = args.reissue.isoformat()
    elif existing:
        if "--release" not in sys.argv and not any(x.startswith("--release=") for x in sys.argv):
            args.release = existing[-1]
        elif args.release < existing[-1]:
            parser.error("Rollback refused")
    reconcile(args)
