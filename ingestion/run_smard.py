"""Build the pilot or a complete-year SMARD DuckDB snapshot, then run dbt tests."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import duckdb

from smard import BERLIN, NATIVE_FROM, download_history, midnight, normalize_pilot, write_json

ROOT = Path(__file__).resolve().parents[1]
SQL_PROJECT = ROOT / "analytics"
PILOT_FILE = ROOT / "phase1_pilot_2025/data/smard_2025-09_2025-10.csv"

BENCHMARKS = {
    # Published SMARD annual summaries (hourly methodology).
    2022: (235.45, 69, "https://www.smard.de/page/home/topic-article/444/211756/der-strommarkt-im-jahr-2023"),
    2023: (95.18, 301, "https://www.smard.de/page/home/topic-article/444/211756/der-strommarkt-im-jahr-2023"),
    2024: (78.51, 457, "https://www.smard.de/page/home/topic-article/211784/215556/der-strommarkt-im-jahr-2024"),
    2025: (89.32, 573, "https://www.smard.de/page/home/topic-article/444/218954/hoechste-pv-einspeisung-in-jedem-quartal"),
}


def seed_warehouse(path: Path, observations: Path, mode: str, start: date, end: date) -> None:
    with duckdb.connect(str(path)) as con:
        con.execute("create schema raw")
        con.execute("create table raw.smard_window(mode varchar, start_utc timestamp, end_utc timestamp)")
        con.execute("insert into raw.smard_window values (?, ?, ?)", [
            mode, midnight(start).replace(tzinfo=None), midnight(end).replace(tzinfo=None),
        ])
        con.execute("""
            create table raw.smard_observation as
            select series, region, resolution_minutes::smallint as resolution_minutes,
                timezone('UTC', start_utc::timestamptz) as start_utc,
                timezone('UTC', end_utc::timestamptz) as end_utc,
                unit, value::decimal(24, 6) as value, source_file
            from read_csv(?, header=true, all_varchar=true, delim=',')
        """, [str(observations)])


def build_models(path: Path, output: Path, *, select: tuple[str, ...] = ()) -> None:
    dbt = Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt")
    env = {**os.environ, "SMARD_DUCKDB_PATH": str(path), "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"}
    command = [str(dbt), "--no-use-colors", "build", "--project-dir", str(SQL_PROJECT),
               "--profiles-dir", str(SQL_PROJECT), "--target-path", str(output / "dbt_target"),
               "--log-path", str(output / "dbt_logs")]
    if select:
        command.extend(["--select", *select, "--indirect-selection", "cautious"])
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def fetch_records(con, query: str) -> list:
    cursor = con.execute(query)
    columns = [c[0] for c in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def check_and_summarize(path: Path, mode: str, start: date, end: date) -> dict:
    with duckdb.connect(str(path), read_only=True) as con:
        yearly = fetch_records(con, """
            select market_year, resolution_minutes, months_in_window, expected_intervals, priced_intervals,
                   negative_hours::double as negative_hours,
                   round(time_weighted_price_eur_mwh, 4) as mean_eur_mwh,
                   round(pv_capture_price_eur_mwh, 4) as pv_capture_eur_mwh
            from market.mart_market_annual order by market_year, resolution_minutes desc
        """)
        if mode == "history":
            for row in yearly:
                if row["resolution_minutes"] == 60 and row["market_year"] in BENCHMARKS:
                    price, hours, url = BENCHMARKS[row["market_year"]]
                    row.update(published_mean_eur_mwh=price, published_negative_hours=hours,
                               mean_delta_eur_mwh=round(row["mean_eur_mwh"] - price, 4),
                               negative_hours_delta=row["negative_hours"] - hours,
                               published_source=url)
        expected = {
            60: int((midnight(end) - midnight(start)).total_seconds() // 3600),
            15: int(max(0, (midnight(end) - midnight(max(start, NATIVE_FROM))).total_seconds()) // 900),
        }
        actual = dict(con.execute("""
            select resolution_minutes, count(*) from market.fct_market_interval group by 1
        """).fetchall())
        if actual != {k: v for k, v in expected.items() if v}:
            raise ValueError(f"Fact interval counts {actual} differ from expected {expected}")
        price_routes = fetch_records(con, """
            select price_basis, count(*) as rows
            from market.fct_market_interval group by 1 order by 1
        """)
        month = fetch_records(con, """
            select strftime(market_month, '%Y-%m') as market_month, resolution_minutes, expected_intervals,
                   priced_intervals, negative_hours::double as negative_hours
            from market.mart_market_monthly order by market_month, resolution_minutes desc
        """)
        total_source = con.execute("select count(*) from raw.smard_observation").fetchone()[0]
        return dict(mode=mode, start_local=str(start), end_local_exclusive=str(end),
                    raw_observations=total_source, modeled_intervals=expected, price_routes=price_routes,
                    annual=yearly, monthly=month)


def build_snapshot(output, observations, mode, start, end):
    with tempfile.TemporaryDirectory(prefix="warehouse-build-", dir=output) as temp:
        pending = Path(temp) / "smard.duckdb"
        seed_warehouse(pending, observations, mode, start, end)
        build_models(pending, output)
        summary = check_and_summarize(pending, mode, start, end)
        pending.replace(output / "smard.duckdb")
    write_json(output / "quality_summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("pilot", "history"))
    parser.add_argument("--from-year", type=int, default=2022)
    parser.add_argument("--through-year", type=int, default=2025)
    parser.add_argument("--refresh", action="store_true", help="Download a fresh history snapshot instead of reusing verified source CSVs")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data/local")
    parser.add_argument("--pilot-file", type=Path, default=PILOT_FILE)
    args = parser.parse_args()
    output = args.data_dir.resolve() / args.mode
    if args.mode == "pilot":
        start, end = date(2025, 9, 1), date(2025, 11, 1)
        observations = normalize_pilot(args.pilot_file, output)
    else:
        if not (2022 <= args.from_year <= args.through_year < date.today().year + 1):
            parser.error("Choose ordered years from 2022 onward")
        start, end = date(args.from_year, 1, 1), date(args.through_year + 1, 1, 1)
        from datetime import datetime
        if end > datetime.now(BERLIN).date():
            parser.error("The final year must already be complete in Europe/Berlin")
        observations, _ = download_history(output, args.from_year, args.through_year, args.refresh)

    summary = build_snapshot(output, observations, args.mode, start, end)
    print(f"Validated {summary['raw_observations']:,} source rows and {summary['modeled_intervals']} market intervals")
    print(f"Warehouse: {output / 'smard.duckdb'}")


if __name__ == "__main__":
    main()
