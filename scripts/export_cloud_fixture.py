"""Copy the verified synthetic marts needed by the hosted Streamlit demo."""

import argparse
import csv
from datetime import datetime, UTC
import hashlib
import io
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "2026-12-02"
FILES = {
    "bi": (
        "market_hourly.csv", "market_native_15m.csv", "day_ahead_intervals.csv", "districts.csv", "installed_capacity.csv",
        "capacity_additions.csv", "bavaria_kreise.geojson", "bavaria_pv_redispatch.csv", "tso_coverage.csv",
    ),
    "bankability": ("annual_comparison.csv", "assumptions.json", "sensitivity_2024_2025.csv"),
    "procurement": ("period_comparison.csv", "assumptions.json", "ppa_break_even.csv", "sensitivity_2024_2025.csv"),
}


def csv_rows(content):
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))


def csv_bytes(rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def synthetic_weather(price_csv):
    berlin = ZoneInfo("Europe/Berlin")
    latitude = math.radians(49.612222)
    longitude = 11.129444
    rows = []
    for row in csv_rows(price_csv):
        if row["resolution_minutes"] != "60":
            continue
        stamp = datetime.fromisoformat(row["start_utc"]).replace(tzinfo=UTC)
        local = stamp.astimezone(berlin)
        day = local.timetuple().tm_yday
        declination = math.radians(23.44) * math.sin(math.tau * (day - 80) / 365)
        hour_angle = math.radians(15 * (stamp.hour + 0.5 - 12) + longitude)
        elevation = (math.sin(latitude) * math.sin(declination)
                     + math.cos(latitude) * math.cos(declination) * math.cos(hour_angle))
        cloud_index = (17 * day + 29 * (local.year - 2025) + 13 * (stamp.hour // 3)) % 41
        transmission = 0.43 + cloud_index / 80
        value = 1060 * max(0, elevation) ** 1.15 * transmission
        rows.append({"start_utc": stamp.isoformat(), "ghi_wm2": f"{value:.1f}"})

    content = csv_bytes(rows)
    through = datetime.fromisoformat(rows[-1]["start_utc"]).astimezone(berlin).date()
    manifest = {
        "location": "Neunkirchen am Brand, Landkreis Forchheim",
        "source": "Synthetic demonstration irradiance",
        "data_status": "synthetic",
        "method": "Solar elevation and deterministic cloud variation independent of price values",
        "market_timezone": "Europe/Berlin",
        "delivery_through": through.isoformat(),
        "hours": len(rows),
        "csv_sha256": hashlib.sha256(content).hexdigest(),
    }
    folder = Path("weather") / RELEASE
    return {
        folder / "forchheim_ghi_hourly.csv": content,
        folder / "forchheim_ghi_manifest.json": (json.dumps(manifest, indent=2) + "\n").encode("utf-8"),
    }


def apply_bavarian_geography(verified, boundaries):
    base = Path("bi") / RELEASE
    source = json.loads(boundaries.read_bytes())
    properties = ("kreis_ags", "kreis_name", "kreis_type", "regierungsbezirk_ags", "regierungsbezirk_name")
    features = [{
        "type": "Feature",
        "properties": {key: feature["properties"][key] for key in properties},
        "geometry": feature["geometry"],
    } for feature in source["features"]]
    districts = sorted((feature["properties"] for feature in features), key=lambda row: row["kreis_ags"])
    keys = [row["kreis_ags"] for row in districts]
    synthetic_keys = sorted(row["kreis_ags"] for row in csv_rows(verified[base / "districts.csv"]))
    if (len(keys) != 96 or len(set(keys)) != 96 or any(len(key) != 5 or not key.startswith("09") for key in keys)
            or len({row["regierungsbezirk_ags"] for row in districts}) != 7):
        raise ValueError("Expected 96 distinct Bavarian BKG districts across seven administrative regions")
    remap = dict(zip(synthetic_keys, keys, strict=True))
    verified[base / "districts.csv"] = csv_bytes([{
        "kreis_ags": row["kreis_ags"],
        "district_label": f"{row['kreis_name']} ({row['kreis_ags']})",
        "kreis_type": row["kreis_type"],
        "regierungsbezirk_name": row["regierungsbezirk_name"],
    } for row in districts])
    for name in ("installed_capacity.csv", "capacity_additions.csv"):
        verified[base / name] = csv_bytes([
            {**row, "kreis_ags": remap[row["kreis_ags"]]} for row in csv_rows(verified[base / name])
        ])

    geography = {
        "source": "BKG VG250",
        "boundary_date": "2025-01-01",
        "attribution": "© BKG (2026) dl-de/by-2-0",
        "licence": "https://www.govdata.de/dl-de/by-2-0",
        "source_information": "https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf",
        "modification": "Bavaria extract and selected attributes. Geometries unchanged.",
    }
    collection = {"type": "FeatureCollection", "features": features, **geography}
    verified[base / "bavaria_kreise.geojson"] = (
        json.dumps(collection, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    return geography


def export(source, output, boundaries=None, *, price_bi=None):
    verified = {}
    for module, names in FILES.items():
        folder = source / module / RELEASE
        index = folder / ("bi_manifest.json" if module == "bi" else "source_manifest.json")
        manifest = json.loads(index.read_text(encoding="utf-8-sig"))
        if manifest.get("data_status") != "synthetic":
            raise ValueError(f"{module} does not identify a synthetic fixture")
        hashes = manifest["sha256" if module == "bi" else "output_hashes"]
        for name in names:
            relative = Path(module) / RELEASE / name
            content = (folder / name).read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            if hashes.get(name) != digest:
                raise ValueError(f"Fixture checksum mismatch: {relative}")
            verified[relative] = content

    if price_bi:
        index = json.loads((price_bi / "bi_manifest.json").read_text(encoding="utf-8-sig"))
        if index.get("data_status") != "synthetic":
            raise ValueError("The extended price mart must come from a synthetic release")
        name = "day_ahead_intervals.csv"
        content = (price_bi / name).read_bytes()
        if hashlib.sha256(content).hexdigest() != index["sha256"].get(name):
            raise ValueError("Extended price mart checksum mismatch")
        verified[Path("bi") / RELEASE / name] = content

    verified.update(synthetic_weather(verified[Path("bi") / RELEASE / "day_ahead_intervals.csv"]))
    geography = apply_bavarian_geography(verified, boundaries) if boundaries else None
    for relative, content in verified.items():
        path = output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    metadata = {
        "release": RELEASE,
        "data_status": "synthetic",
        "sha256": {path.as_posix(): hashlib.sha256(content).hexdigest() for path, content in verified.items()},
    }
    if geography:
        metadata["geography"] = geography
    (output / "bi" / RELEASE / "bi_manifest.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Exported {len(verified)} verified synthetic marts and a manifest to {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "data/local/fixture")
    parser.add_argument("--output", type=Path, default=ROOT / "data/demo")
    parser.add_argument("--bkg-boundaries", type=Path, help="Local VG250 Bavaria GeoJSON pinned to 1 January 2025")
    parser.add_argument("--price-bi", type=Path, help="Verified synthetic BI folder for the extended price explorer")
    options = parser.parse_args()
    export(options.source, options.output, options.bkg_boundaries, price_bi=options.price_bi)
