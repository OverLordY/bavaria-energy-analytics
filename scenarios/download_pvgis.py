"""Download an hourly PVGIS 6 reference profile for each Berlin settlement year."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import hashlib
from io import StringIO
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

URL = "https://photovoltaic-geographic-information-system.ec.europa.eu/api/v6/power/broadband"
BERLIN = ZoneInfo("Europe/Berlin")


def retrieve(year, out, pv, dataset):
    first = datetime(year, 1, 1, tzinfo=BERLIN).astimezone(timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=BERLIN).astimezone(timezone.utc)
    stem = f"pvgis6_{year}" if dataset == "SARAH-3" else f"pvgis6_era5_{year}"
    params = {
        "latitude": pv["latitude"], "longitude": pv["longitude"], "surface_orientation": pv["azimuth_deg_north"],
        "surface_tilt": pv["tilt_deg"], "start_time": first.strftime("%Y-%m-%dT%H:%M:%S"),
        "end_time": end.strftime("%Y-%m-%dT%H:%M:%S"), "frequency": "Hourly", "timezone": "UTC",
        "irradiance_source": dataset, "horizon_profile": "PVGIS",
        "photovoltaic_module": pv["module"], "system_efficiency": pv["pvgis_system_efficiency"],
        "peak-power": 1000 * pv["nominal_mwp"], "verbose": 0, "csv": f"{stem}.csv",
    }
    request_url = URL + "?" + urlencode(params)
    path = out / f"{stem}.csv"
    sidecar = path.with_suffix(".source.json")
    if path.exists() and sidecar.exists():
        saved = json.loads(sidecar.read_text(encoding="utf-8"))
        if saved["url"] != request_url or saved["sha256"] != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError(f"{year} differs from archived request or checksum")
        return
    for attempt in range(3):
        try:
            request = Request(request_url, headers={"Accept": "text/csv", "User-Agent": "Bavaria solar and storage research/1.0"})
            with urlopen(request, timeout=100) as response:
                raw = response.read()
                source_time = response.headers.get("Date")
            data = list(csv.DictReader(StringIO(raw.decode("utf-8-sig"))))
            expected = int((end - first).total_seconds() / 3600)
            if len(data) != expected or not all("Power" in row and "Time" in row for row in data):
                raise ValueError(f"{year}: {len(data)} rows, expected {expected}")
            raw_pending = path.with_suffix(".csv.tmp")
            meta_pending = sidecar.with_suffix(".json.tmp")
            raw_pending.write_bytes(raw)
            meta_pending.write_text(json.dumps({
                "url": request_url, "http_date": source_time, "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "sha256": hashlib.sha256(raw).hexdigest(), "rows": len(data), "utc_first": first.isoformat(),
                "utc_end_exclusive": end.isoformat(), "year": year,
            }, indent=2) + "\n", encoding="utf-8")
            raw_pending.replace(path)
            meta_pending.replace(sidecar)
            print(year, len(data), data[0]["Time"], data[-1]["Time"], flush=True)
            return
        except HTTPError as error:
            if error.code not in {408, 429, 500, 502, 503, 504}:
                raise ValueError(f"PVGIS {dataset} {year} was unavailable (HTTP {error.code}). "
                                 "Check the provider's published coverage or use a verified local archive.") from error
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--assumptions", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--dataset", choices=("SARAH-3", "ERA5"), default="SARAH-3")
    p.add_argument("--from-year", type=int, default=2022)
    p.add_argument("--through-year", type=int, default=2025)
    a = p.parse_args()
    if not (2022 <= a.from_year <= a.through_year < datetime.now(BERLIN).year):
        p.error("Choose complete Berlin calendar years from 2022 onward.")
    settings = json.loads(a.assumptions.read_text(encoding="utf-8"))["pv"]
    a.output.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda y: retrieve(y, a.output, settings, a.dataset), range(a.from_year, a.through_year + 1)))
