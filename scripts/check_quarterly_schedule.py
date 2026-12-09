"""Rehearse the four 2027 quarter closes and a repeat on synthetic inputs."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

import duckdb

from update_year_close import ROOT, digest, read_json

CLOSES = {
    "2027-Q1": ("2027-04-01", 2159),
    "2027-Q2": ("2027-07-01", 2184),
    "2027-Q3": ("2027-10-01", 2208),
    "2027-Q4": ("2028-01-01", 2209),
}


def reconcile(baseline, output, as_of):
    command = [sys.executable, "-X", "utf8", str(ROOT / "scripts/run_quarterly_updates.py"),
               "--synthetic", "--baseline", str(baseline), "--output", str(output), "--as-of", as_of]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", check=False)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    state = json.loads(result.stdout)
    for row in state["quarters"]:
        if row["status"] not in {"ready", "open"}:
            log = Path(row["log"]).read_text(encoding="utf-8") if "log" in row else row.get("detail", "")
            raise RuntimeError(f"{row['quarter']} {row['status']}\n{log}")
    assert state["data_status"] == "synthetic" and state["as_of"] == as_of
    return state


def check_quarter(output, hours):
    manifest = read_json(output / "quarter_manifest.json")
    assert manifest["matched_driver_hours"] == {"2026": hours, "2027": hours}
    checks = [
        ("mart_market_hour", hours),
        ("mart_market_quarter", hours * 4),
    ]
    with duckdb.connect(str(output / "history/smard.duckdb"), read_only=True) as db:
        for table, expected in checks:
            result = db.execute(f"""
                SELECT count(*), count(DISTINCT start_utc), count(price_eur_mwh) FROM market.{table}
            """).fetchone()
            assert result == (expected, expected, expected), (table, result, expected)
    with duckdb.connect() as db:
        matched = db.execute("""
            SELECT delivery_year, count(*), count(price_eur_mwh), count(ghi_wm2)
            FROM read_parquet(?) GROUP BY delivery_year ORDER BY delivery_year
        """, [str(output / "price-drivers/price_driver_hours.parquet")]).fetchall()
    assert matched == [(year, hours, hours, hours) for year in (2026, 2027)], matched


def check_schedule(baseline, output):
    assert not output.exists(), f"Use an empty rehearsal output: {output}"
    before_first = reconcile(baseline, output, "2027-03-31")
    assert not before_first["changed"] and not before_first["complete"]
    assert all(row["status"] == "open" for row in before_first["quarters"])

    checksums = {}
    for quarter, (day, hours) in CLOSES.items():
        state = reconcile(baseline, output, day)
        assert state["changed"] == [quarter], state
        assert [row["quarter"] for row in state["quarters"] if row.get("built")] == [quarter], state
        assert [row["quarter"] for row in state["quarters"] if row["status"] == "ready"] == [*checksums, quarter]
        assert state["complete"] == (quarter == "2027-Q4")
        check_quarter(output / quarter, hours)
        checksums[quarter] = digest(output / quarter / "quarter_manifest.json")
        print(f"{quarter}: {hours:,} matched hours per year, {hours * 4:,} native quarter-hours in 2027")

    repeat = reconcile(baseline, output, "2028-01-03")
    assert repeat["complete"] and not repeat["changed"]
    assert all(row["status"] == "ready" and not row.get("built") for row in repeat["quarters"])
    assert checksums == {quarter: digest(output / quarter / "quarter_manifest.json") for quarter in CLOSES}
    print("All four quarterly releases are complete; the repeat verified them without rebuilding.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    check_schedule(args.baseline.resolve(), args.output.resolve())
