"""Download and normalize hourly SARAH-3 irradiance for Neunkirchen am Brand."""

import argparse
import csv
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
from math import cos, isfinite, radians, sin, tau
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
BERLIN = ZoneInfo("Europe/Berlin")
POINT = (49.612222, 11.129444)
MODEL = "eumetsat_sarah3"
FIELD = "shortwave_radiation"
HOUR = timedelta(hours=1)
START = date(2025, 1, 1)
ENDPOINT = "https://satellite-api.open-meteo.com/v1/archive"
REFERENCE = "https://www.statistik.bayern.de/mam/produkte/statistik_kommunal/2024/09474154.pdf#page=3"


def midnight(day):
    return datetime.combine(day, time(), tzinfo=BERLIN).astimezone(UTC)


def normalize_year(data, name, first_end, last_end):
    if data["utc_offset_seconds"] != 0 or data["hourly_units"][FIELD] != "W/m²":
        raise ValueError(f"Unexpected time zone or irradiance unit in {name}")
    entries = {}
    for stamp, value in zip(data["hourly"]["time"], data["hourly"][FIELD], strict=True):
        end = datetime.fromisoformat(stamp).replace(tzinfo=UTC)
        if not first_end <= end <= last_end:
            continue
        if end in entries or end.minute or end.second or end.microsecond:
            raise ValueError(f"Misaligned or duplicate interval ending {end}")
        if value is not None and (not isfinite(value) or not 0 <= value <= 1400):
            raise ValueError(f"Out-of-range irradiance at {end}: {value}")
        entries[end] = value
    expected = (last_end - first_end) // HOUR + 1
    return [(end - HOUR, entries.get(end)) for end in (first_end + i * HOUR for i in range(expected))]


def fetch_year(destination, first, last, *, require_complete=False):
    # The API labels each hourly mean with the END of the preceding UTC hour.
    first_end = midnight(first) + HOUR
    last_end = midnight(last + timedelta(days=1))
    url = f"{ENDPOINT}?{urlencode(dict(latitude=POINT[0], longitude=POINT[1], models=MODEL, timezone='UTC',
                                      hourly=FIELD, start_date=first_end.date(), end_date=last_end.date()))}"
    name = f"sarah3_{first}_{last}.json"
    path = destination / name
    raw = path.read_bytes() if path.is_file() else None
    data = json.loads(raw) if raw is not None else None
    rows = normalize_year(data, name, first_end, last_end) if data is not None else []
    if raw is None or (require_complete and any(value is None for _, value in rows)):
        with urlopen(url, timeout=60) as response:
            raw = response.read()
        data = json.loads(raw)
        rows = normalize_year(data, name, first_end, last_end)
        if require_complete and any(value is None for _, value in rows):
            raise ValueError(f"Forchheim SARAH-3 is incomplete for {first} to {last}; retry when the archive is complete")
        temp = path.with_suffix(".json.tmp")
        temp.write_bytes(raw)
        temp.replace(path)

    summary = coverage(first, last, rows)
    return rows, {
        **summary,
        "file": f"raw/{name}", "url": url, "sha256": sha256(raw).hexdigest(),
        "archive_file_saved_at_utc": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
        "grid_latitude": data["latitude"], "grid_longitude": data["longitude"],
    }


def coverage(first, last, rows):
    observed = [value for _, value in rows if value is not None]
    return {
        "from_delivery_date": first.isoformat(), "through_delivery_date": last.isoformat(),
        "expected_hours": len(rows), "observed_hours": len(observed), "missing_hours": len(rows) - len(observed),
        "max_wm2": max(observed, default=None),
    }


def synthetic_year(first, last):
    latitude = radians(POINT[0])
    start, stop = midnight(first), midnight(last + timedelta(days=1))
    rows = []
    for i in range((stop - start) // HOUR):
        stamp = start + i * HOUR
        local = stamp.astimezone(BERLIN)
        day = local.timetuple().tm_yday
        declination = radians(23.44) * sin(tau * (day - 80) / 365)
        hour_angle = radians(15 * (stamp.hour + 0.5 - 12) + POINT[1])
        elevation = sin(latitude) * sin(declination) + cos(latitude) * cos(declination) * cos(hour_angle)
        cloud_index = (17 * day + 29 * (local.year - 2025) + 13 * (stamp.hour // 3)) % 41
        value = 1060 * max(0, elevation) ** 1.15 * (0.43 + cloud_index / 80)
        rows.append((stamp, round(value, 1)))
    return rows, coverage(first, last, rows)


def write_hourly(output, records):
    data = output / "forchheim_ghi_hourly.csv"
    with data.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["start_utc", "ghi_wm2"])
        writer.writerows((start.isoformat(), value) for start, value in records)
    return data


def build(output, through, *, synthetic=False, require_complete=False):
    if through < START:
        raise ValueError(f"The weather layer starts on {START}")
    output.mkdir(parents=True, exist_ok=True)
    raw = output / "raw"
    if not synthetic:
        raw.mkdir(exist_ok=True)
    records, sources = [], []
    for year in range(START.year, through.year + 1):
        first, last = date(year, 1, 1), min(date(year, 12, 31), through)
        if synthetic:
            rows, source = synthetic_year(first, last)
        else:
            rows, source = fetch_year(raw, first, last, require_complete=require_complete)
        records.extend(rows)
        sources.append(source)
    if not synthetic and len({(source["grid_latitude"], source["grid_longitude"]) for source in sources}) != 1:
        raise ValueError("Grid cell changed between archive requests")
    if not any(value is not None for _, value in records):
        raise ValueError("No irradiance values in the requested period")

    data = write_hourly(output, records)
    manifest = {
        "data_status": "synthetic" if synthetic else "historical_satellite_estimate",
        "market_timezone": "Europe/Berlin",
        "location": "Neunkirchen am Brand, Landkreis Forchheim",
        "reference_latitude": POINT[0], "reference_longitude": POINT[1],
        "coordinate_source": REFERENCE,
        "delivery_through": through.isoformat(), "manifest_built_at_utc": datetime.now(UTC).isoformat(),
        "exports": sources, "csv_sha256": sha256(data.read_bytes()).hexdigest(),
    }
    if synthetic:
        manifest.update(source="Synthetic demonstration irradiance", time_alignment="UTC delivery hour start")
    else:
        manifest.update(
            source="EUMETSAT CM SAF SARAH-3 via Open-Meteo Satellite Radiation API",
            source_doi="https://doi.org/10.5676/EUM_SAF_CM/SARAH/V003",
            api_documentation="https://open-meteo.com/en/docs/satellite-radiation-api",
            time_alignment="API UTC ending-hour timestamp minus one hour; join to SMARD UTC start",
        )
    (output / "forchheim_ghi_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Weather layer {START} through {through}: {sum(r['observed_hours'] for r in sources)}/{len(records)} observed hours")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, required=True, help="Last Berlin delivery date, inclusive")
    parser.add_argument("--output", type=Path, default=ROOT / "data/local/weather/2026-12-02")
    parser.add_argument("--synthetic", action="store_true", help="Generate a weather fixture without downloads")
    parser.add_argument("--require-complete", action="store_true", help="Require a value for every delivery hour")
    args = parser.parse_args()
    build(args.output, args.through, synthetic=args.synthetic, require_complete=args.require_complete)
