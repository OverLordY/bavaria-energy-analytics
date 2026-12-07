"""Copy the verified synthetic marts needed by the hosted Streamlit demo."""

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "2026-12-02"
FILES = {
    "bi": (
        "market_hourly.csv", "market_native_15m.csv", "districts.csv", "installed_capacity.csv",
        "capacity_additions.csv", "bavaria_kreise.geojson", "bavaria_pv_redispatch.csv", "tso_coverage.csv",
    ),
    "bankability": ("annual_comparison.csv", "assumptions.json", "sensitivity_2024_2025.csv"),
    "procurement": ("period_comparison.csv", "assumptions.json", "ppa_break_even.csv", "sensitivity_2024_2025.csv"),
}


def export(source, output):
    verified = {}
    manifest_hashes = {}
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
            manifest_hashes[relative.as_posix()] = digest
            verified[relative] = content

    for relative, content in verified.items():
        path = output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    metadata = {"release": RELEASE, "data_status": "synthetic", "sha256": manifest_hashes}
    (output / "bi" / RELEASE / "bi_manifest.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Exported {len(verified)} verified synthetic marts and a manifest to {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "data/local/fixture")
    parser.add_argument("--output", type=Path, default=ROOT / "data/demo")
    options = parser.parse_args()
    export(options.source, options.output)
