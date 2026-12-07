"""Record the public Bayernwerk table's monthly search counts without exporting its rows."""

import argparse
import calendar
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timezone
import json
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import urlopen

PUBLIC_API = "https://redispatchdaten.de/api/v1"


def check_window(window):
    first, last = window
    params = {"type": "finished", "tenant": "bag", "chunkNr": 1, "chunkSize": 1,
              "orderBy": "start", "orderDirection": "desc", "start": first, "end": last}
    url = f"{PUBLIC_API}?{urlencode(params)}"
    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as reply:
                content = json.load(reply)
                source_date = reply.headers.get("Date")
            count = int(content["count"])
            sample = content["data"]
            if len(sample) != min(1, count):
                raise ValueError(f"Unexpected sample length for {first}")
            last_start = None
            if sample:
                row = sample[0]
                last_start = datetime.fromisoformat(row["start"])
                if row["tenant"] != "bag" or not first <= last_start.date() <= last:
                    raise ValueError(f"Date filter or provider mismatch for {first}")
            return {
                "publication_month": first.strftime("%Y-%m"), "filter_start": first, "filter_end": last,
                "operator": "bag", "reported_rows": count, "max_observed_start_local": last_start,
                "above_public_single_export_limit": count > 100000, "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "source_http_date": source_date, "source_url": url,
            }
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def run(as_of, output):
    windows = []
    for year in range(2024, as_of.year + 1):
        for month in range(1, 13):
            first = date(year, month, 1)
            if first <= as_of:
                last = date(year, month, calendar.monthrange(year, month)[1])
                windows.append((first, min(last, as_of)))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(check_window, windows))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, results[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)
    print(f"{len(results)} windows; {sum(bool(r['reported_rows']) for r in results)} with rows; "
          f"{sum(r['above_public_single_export_limit'] for r in results)} over the site limit", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--as-of", type=date.fromisoformat, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    run(a.as_of, a.output)
