"""Export the verified synthetic annual comparison for Community Cloud."""

import argparse
import json
from pathlib import Path

from update_year_close import ROOT, digest, read_json, require, verify_release

MARKET = "history/quality_summary.json"
DRAFT = "findings_2025_2026.md"
YEARS = (2025, 2026)


def compact_market(quality):
    fields = ("mode", "end_local_exclusive", "modeled_intervals")
    return {
        **{field: quality[field] for field in fields},
        "annual": [row for row in quality["annual"] if row["market_year"] in YEARS],
        "monthly": [row for row in quality["monthly"] if row["resolution_minutes"] == 60
                    and int(row["market_month"][:4]) in YEARS],
    }


def write_json(path, content):
    path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8", newline="\n")


def export(source, output):
    original = verify_release(source, "synthetic")
    require(original.get("release_scope", "full") == "full", "Use the full synthetic annual release.")
    bi = f"bi/{original['release']}/bi_manifest.json"
    original_bi = read_json(source / bi)
    quality = read_json(source / MARKET)
    require(original_bi["data_status"] == quality["mode"] == "synthetic", "The inputs must be synthetic.")
    draft = (source / DRAFT).read_text(encoding="utf-8")
    require("**Synthetic rehearsal.**" in draft, "The findings must be marked synthetic.")

    (output / MARKET).parent.mkdir(parents=True, exist_ok=True)
    (output / bi).parent.mkdir(parents=True, exist_ok=True)
    write_json(output / MARKET, compact_market(quality))
    write_json(output / bi, {key: original_bi[key] for key in ("data_status", "release")})
    (output / DRAFT).write_text(draft, encoding="utf-8", newline="\n")
    fields = ("release", "data_status", "market_intervals", "hourly_extensions_through",
              "forchheim_weather_hours", "price_driver_hours")
    write_json(output / "year_close_manifest.json", {
        **{key: original[key] for key in fields}, "release_scope": "full",
        "sha256": {file: digest(output / file) for file in (MARKET, bi, DRAFT)},
    })
    print(f"Exported the synthetic annual findings and 24 monthly chart rows to {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Verified full synthetic annual release")
    parser.add_argument("--output", type=Path, default=ROOT / "data/demo/annual/2026-vs-2025")
    args = parser.parse_args()
    try:
        export(args.source, args.output)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Annual demo export stopped: {error}\n")
