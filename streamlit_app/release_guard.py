"""Offline integrity checks shared by release producers and readers."""
from datetime import date
from pathlib import Path
import hashlib
import json

EXPECTED = {"60": 43824, "15": 43876}
CLOSE = date(2027, 1, 1)
THROUGH = date(2026, 12, 31)

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_market(quality):
    intervals = {str(minutes): count for minutes, count in quality["modeled_intervals"].items()}
    require(intervals == EXPECTED and quality["end_local_exclusive"] == str(CLOSE),
            "Incorrect 2026 market coverage")
    annual = {(row["market_year"], row["resolution_minutes"]): row for row in quality["annual"]}
    for key, hours in {(2025, 60): 8760, (2026, 60): 8760, (2025, 15): 8836, (2026, 15): 35040}.items():
        row = annual.get(key, {})
        require(row.get("expected_intervals") == row.get("priced_intervals") == hours,
                f"Incomplete SMARD priced intervals for {key[0]} at {key[1]} minutes")
    return annual


def verify_release(root, status):
    manifest = read_json(root / "year_close_manifest.json")
    require(manifest["data_status"] == status and manifest["market_intervals"] == EXPECTED
            and manifest["hourly_extensions_through"] == THROUGH.isoformat(),
            "Use the verified 2026 annual release of the same data type")
    version = manifest["release"]
    scope = manifest.get("release_scope", "full")
    require(scope in {"quarterly_baseline", "full"}, "Unrecognized annual release scope")
    hashes = manifest["sha256"]
    needed = ["history/smard.duckdb", "history/quality_summary.json", "findings_2025_2026.md",
              f"weather/{version}/forchheim_ghi_hourly.csv", f"weather/{version}/forchheim_ghi_manifest.json"]
    if scope == "full":
        needed += [f"{module}/{version}/source_manifest.json" for module in ("bankability", "procurement")]
    require(all(path in hashes for path in needed), "Missing checksums in the annual release")
    require(date.fromisoformat(version).isoformat() == version, "Invalid release ID")
    modules = {"bi": ("bi_manifest.json", "sha256", {"day_ahead_intervals.csv", "day_ahead_intervals.parquet"})}
    if scope == "full":
        modules["bi"][2].update({"districts.csv", "market_hourly.csv", "installed_capacity.csv"})
        modules.update({
            "bankability": ("source_manifest.json", "output_hashes", {"annual_comparison.csv", "scenario_intervals.parquet"}),
            "procurement": ("source_manifest.json", "output_hashes", {"period_comparison.csv", "daily_comparison.csv"}),
        })
        modules["bi"][2].update({"bavaria_kreise.geojson", "bavaria_kreise.topojson"})
        modules["bi"][2].update(f"{table}.{ext}" for table in (
            "bavaria_pv_redispatch", "capacity_additions", "day_ahead_intervals", "districts",
            "germany_renewable_redispatch", "installed_capacity", "market_hourly", "market_native_15m",
            "months", "tso_coverage") for ext in ("csv","parquet"))
        for mod in ("bankability", "procurement"):
            modules[mod][2].update({"assumptions.json", "quality.json", "manual_control.csv", mod+".duckdb"})
    for module, (filename, key, required) in modules.items():
        relative = f"{module}/{version}/{filename}"
        require(relative in hashes, f"Unsigned inventory: {relative}")
        inventory = read_json(root / relative)
        if module == "bi":
            require(inventory["release"] == version and inventory["data_status"] == status, "BI release mismatch")
        items = inventory[key]
        require(isinstance(items, dict) and required <= items.keys(), f"Incomplete inventory: {module}")
        for name, checksum in items.items():
            file = root / module / version / name
            require(Path(name).name == name and file.resolve().is_relative_to(root.resolve())
                    and file.is_file() and digest(file) == checksum, f"Invalid {module} output: {name}")
    for relative, expected in hashes.items():
        require((root / relative).resolve().is_relative_to(root.resolve()), "Invalid archive path")
        require(digest(root / relative) == expected, f"Archived output changed: {relative}")
    quality = read_json(root / "history/quality_summary.json")
    require(quality["mode"] == ("synthetic" if status == "synthetic" else "history"),
            "Warehouse mode mismatch")
    check_market(quality)
    return manifest
