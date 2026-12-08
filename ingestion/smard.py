"""Download SMARD CSV exports and normalize their source intervals to UTC."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

UTC = timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")
NATIVE_FROM = date(2025, 10, 1)
ENDPOINT = "https://www.smard.de/nip-download-manager/nip/download/market-data"
ATTRIBUTION = "Bundesnetzagentur | SMARD.de"
FIELDS = (
    "series", "region", "resolution_minutes", "start_utc", "end_utc",
    "unit", "value", "source_file",
)
EXPORTS = {
    "price": ((8004169, "Germany/Luxembourg [€/MWh]", "day_ahead"),),
    "generation": (
        (1004068, "Photovoltaics [MWh]", "pv_actual"),
        (1004067, "Wind onshore [MWh]", "wind_onshore_actual"),
        (1001225, "Wind offshore [MWh]", "wind_offshore_actual"),
    ),
    "load": ((5000410, "grid load [MWh]", "net_load_actual"),),
}
REGIONS = {"day_ahead": "DE-LU", **{entry[2]: "DE" for group in ("generation", "load") for entry in EXPORTS[group]}}
PILOT_HEADER = (
    "series", "source_id", "region", "resolution", "interval_start_utc",
    "interval_end_utc", "interval_start_local", "unit", "value",
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, value: object) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), BERLIN).astimezone(UTC)


def clock_text(when: datetime) -> str:
    """SMARD's English CSV labels; avoid Windows locale-specific strftime."""
    local = when.astimezone(BERLIN)
    month = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")[local.month - 1]
    return (f"{month} {local.day}, {local.year} {local.hour % 12 or 12}:"
            f"{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}")


def request_export(body: dict) -> bytes:
    request = Request(ENDPOINT, json.dumps(body).encode(), {
        "Content-Type": "application/json",
        "User-Agent": "Bavaria solar and storage research/1.0",
    })
    for attempt in range(3):
        try:
            with urlopen(request, timeout=60) as response:
                return response.read()
        except HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise
            delay = exc.headers.get("Retry-After", "")
            time.sleep(min(int(delay), 30) if delay.isdigit() else 2 ** attempt)
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("SMARD export retries exhausted")


def amount(text: str) -> str | None:
    text = text.strip()
    if text in {"", "-", "–", "—"}:
        return None
    value = Decimal(text.replace(",", ""))
    if not value.is_finite() or not math.isfinite(float(value)):
        raise ValueError(f"Nonfinite SMARD value {text!r}")
    return str(value)


def get_export(kind: str, start: date, end: date, source_dir: Path, refresh: bool) -> tuple[bytes, dict]:
    source_dir.mkdir(parents=True, exist_ok=True)
    file = source_dir / f"{kind}_{start}_{end}.csv"
    metadata = file.with_suffix(".json")
    body = {"request_form": [{
        "format": "CSV", "moduleIds": [m[0] for m in EXPORTS[kind]], "region": "DE",
        "timestamp_from": int(midnight(start).timestamp() * 1000),
        "timestamp_to": int(midnight(end).timestamp() * 1000) - 1,
        "type": "discrete", "language": "en",
    }]}
    if not refresh and file.is_file() and metadata.is_file():
        blob = file.read_bytes()
        manifest = json.loads(metadata.read_text(encoding="utf-8"))
        if manifest["payload"] == body and sha256(blob) == manifest["sha256"]:
            return blob, manifest
        raise ValueError(f"SMARD cached export failed its hash or request check: {file}")
    blob = request_export(body)
    # Check type and interval labels before caching an HTTP success response.
    rows = parse_export(blob, kind, start, end)
    manifest = {
        "source_file": file.name, "endpoint": ENDPOINT, "payload": body,
        "from_local": start.isoformat(), "to_local_exclusive": end.isoformat(),
        "bytes": len(blob), "sha256": sha256(blob), "intervals": len(rows),
        "retrieved_at_utc": datetime.now(UTC).isoformat(),
    }
    temporary = file.with_suffix(".csv.tmp")
    temporary.write_bytes(blob)
    temporary.replace(file)
    write_json(metadata, manifest)
    return blob, manifest


def parse_export(blob: bytes, kind: str, start: date, end: date) -> list:
    reader = csv.reader(io.StringIO(blob.decode("utf-8-sig"), newline=""), delimiter=";")
    header = next(reader, [])
    if header[:2] != ["Start date", "End date"]:
        raise ValueError(f"SMARD export {kind}: unexpected or missing time columns")
    columns = {}
    for _, label, series in EXPORTS[kind]:
        matching = [index for index, name in enumerate(header) if name.startswith(label)]
        if len(matching) != 1:
            raise ValueError(f"SMARD export {kind}: expected exactly one {label!r} column, got {header}")
        columns[series] = matching[0]
    instant, stop = midnight(start), midnight(end)
    step = timedelta(minutes=15)
    records = []
    for line, row in enumerate(reader, 2):
        if not row:
            continue
        if instant >= stop or len(row) != len(header):
            raise ValueError(f"SMARD export {kind}: extra interval or malformed line {line}")
        following = instant + step
        # CSV end labels add 15 wall-clock minutes, including across DST.
        # The canonical end still advances 15 elapsed minutes in UTC.
        expected = [clock_text(instant), clock_text(instant.astimezone(BERLIN) + step)]
        if row[:2] != expected:
            raise ValueError(f"SMARD export {kind}, line {line}: dates {row[:2]} != {expected}")
        records.append((instant, {s: amount(row[i]) for s, i in columns.items()}))
        instant = following
    if instant != stop:
        raise ValueError(f"SMARD export {kind}: stopped at {instant}, expected {stop}")
    return records


def observation(series: str, minutes: int, start: datetime, value: str | None, source_file: str) -> tuple:
    unit = "EUR/MWh" if series == "day_ahead" else "MWh"
    return series, REGIONS[series], minutes, start.isoformat(), (start + timedelta(minutes=minutes)).isoformat(), unit, value, source_file


def write_export(writer: csv.writer, rows: list, source_file: str) -> None:
    i = 0
    while i < len(rows):
        start, values = rows[i]
        if "day_ahead" in values and start < midnight(NATIVE_FROM):
            four = rows[i:i + 4]
            values_in_hour = {r[1]["day_ahead"] for r in four}
            if start.minute != 0 or len(four) != 4 or len(values_in_hour) != 1:
                raise ValueError(f"Pre-switch SMARD export must repeat one hourly value: {start}")
            writer.writerow(observation("day_ahead", 60, start, values_in_hour.pop(), source_file))
            i += 4
        else:
            for series, value in values.items():
                writer.writerow(observation(series, 15, start, value, source_file))
            i += 1


def download_history(output: Path, start_year: int, end_year: int, refresh: bool) -> tuple[Path, dict]:
    windows = ((date(year, 1, 1), date(year + 1, 1, 1)) for year in range(start_year, end_year + 1))
    return download_windows(output, windows, refresh)


def download_windows(output, windows, refresh):
    output.mkdir(parents=True, exist_ok=True)
    normalized = output / "observations.csv"
    temporary = output / "observations.csv.tmp"
    manifest = {"attribution": ATTRIBUTION, "timezone": "Europe/Berlin", "exports": []}
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        for start, end in windows:
            for kind in EXPORTS:
                blob, record = get_export(kind, start, end, output / "source_csv", refresh)
                write_export(writer, parse_export(blob, kind, start, end), record["source_file"])
                manifest["exports"].append(record)
                print(f"SMARD {start} through {end} (exclusive) {kind}: {record['intervals']:,} source intervals", flush=True)
    temporary.replace(normalized)
    manifest["normalized_sha256"] = sha256(normalized.read_bytes())
    write_json(output / "source_manifest.json", manifest)
    return normalized, manifest


def normalize_pilot(source: Path, output: Path) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    dest = output / "observations.csv"
    temporary = output / "observations.csv.tmp"
    with source.open(encoding="utf-8-sig", newline="") as incoming, temporary.open("w", encoding="utf-8", newline="") as outgoing:
        reader = csv.DictReader(incoming)
        if tuple(reader.fieldnames or ()) != PILOT_HEADER:
            raise ValueError("Unexpected pilot CSV schema")
        writer = csv.writer(outgoing)
        writer.writerow(FIELDS)
        for row in reader:
            series, region = row["series"], row["region"]
            start, end = (datetime.fromisoformat(row[k]) for k in ("interval_start_utc", "interval_end_utc"))
            minutes = {"hour": 60, "quarterhour": 15}[row["resolution"]]
            expected_unit = "EUR/MWh" if series == "day_ahead" else "MWh"
            if region != REGIONS[series] or row["unit"] != expected_unit or end - start != timedelta(minutes=minutes):
                raise ValueError(f"Unexpected pilot source contract: {series}, {start}")
            writer.writerow(observation(series, minutes, start.astimezone(UTC), amount(row["value"]), source.name))
    temporary.replace(dest)
    write_json(output / "source_manifest.json", {
        "attribution": ATTRIBUTION, "source_file": source.name, "source_sha256": sha256(source.read_bytes()),
        "normalized_sha256": sha256(dest.read_bytes()), "timezone": "Europe/Berlin",
    })
    return dest
