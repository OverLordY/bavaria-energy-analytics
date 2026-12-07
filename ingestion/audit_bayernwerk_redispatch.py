"""Check exact EEG key to BKG Gemeinde joins for a Bayernwerk RSS sample."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

TENN = "https://www.netztransparenz.de/cdn/files/5356665b-8b4e-4181-29cc-08defc51206b/tennet%20tso%20gmbh%20eeg-zahlungen%20stammdaten%202025.zip"
AMP = "https://www.netztransparenz.de/cdn/files/61f62098-ff56-4ce7-29fe-08defc51206b/amprion%20gmbh%20eeg-zahlungen%20anlagenstammdaten%202025.zip"
RSS = "https://redispatchdaten.de/api/legacy/rss/finished?networkoperator=bag"


def hash_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_rss(path):
    samples = []
    for item in ET.parse(path).findall("./channel/item"):
        fields = {}
        for line in (item.findtext("description") or "").splitlines():
            if ": " in line:
                key, value = line.split(": ", 1)
                fields[key] = value.strip()
        if fields.get("Netzbetreiber") != "bag":
            raise ValueError("Unexpected network operator in Bayernwerk filter")
        datetime.fromisoformat(fields["Start"])
        samples.append({"operator_record_id": (item.findtext("guid") or "").split(":")[-1],
                        "operation_id": fields.get("Einsatz-ID"), "started_local": fields["Start"],
                        "ended_local": fields["Ende"], "reason": fields.get("Ursache"),
                        "publishes_bottleneck_text": bool(fields.get("Ort Engpass")),
                        "eeg_key": fields.get("Anlagenschlüssel", "")})
    ids = {row["operator_record_id"] for row in samples}
    if not samples or len(samples) != len(ids) or not all(i.isdigit() for i in ids):
        raise ValueError("Bayernwerk RSS IDs are empty or duplicated")
    return samples


def master_matches(path, key_column, keys):
    records = defaultdict(set)
    count = 0
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.lower().endswith(".csv"):
                continue
            with archive.open(name) as stream:
                reader = csv.DictReader(io.TextIOWrapper(stream, encoding="cp1252", newline=""), delimiter=";")
                if key_column not in (reader.fieldnames or []):
                    raise ValueError(f"{name} missing {key_column}")
                for row in reader:
                    count += 1
                    key = (row.get(key_column) or "").strip()
                    if key in keys:
                        records[key].add(((row.get("Gemeindeschluessel") or "").strip(),
                                          (row.get("EEG_Mastr_Nr") or "").strip(),
                                          (row.get("Netzabgang") or "").strip(),
                                          (row.get("Ausserbetriebnahme") or "").strip()))
    return records, count


def classify(row, tennet, amprion, bkg):
    key = row["eeg_key"]
    if re.fullmatch(r"E[A-Z0-9]{32}", key) is None:
        return "missing_or_invalid_key", None, None
    if key in tennet and key in amprion:
        return "present_in_two_master_sources", None, None
    if key not in tennet:
        status = "amprion_without_municipality_ags" if key in amprion else "absent_from_selected_eeg_masters"
        return status, None, None
    records = tennet[key]
    codes = {record[0] for record in records}
    if len(codes) != 1:
        return "ambiguous_municipality_ags", None, None
    ags = next(iter(codes))
    if ags not in bkg:
        return "municipality_ags_not_in_bavaria_bkg", ags or None, None
    if all(offgrid or retired for _, _, offgrid, retired in records):
        return "only_departed_or_retired_in_master", ags, None
    return "matched_2025_master_to_bkg", ags, bkg[ags]["kreis_ags"]


def run(args):
    with args.bkg.open(encoding="utf-8", newline="") as f:
        bkg = {r["gemeinde_ags"]: r for r in csv.DictReader(f)}
    sample = read_rss(args.rss)
    keys = {row["eeg_key"] for row in sample if row["eeg_key"]}
    tennet, t_count = master_matches(args.tennet, "EEG_Anlagenschluessel", keys)
    amprion, a_count = master_matches(args.amprion, "EEG-Anlagenschluessel", keys)
    checks = Counter()
    for row in sample:
        status, ags, district = classify(row, tennet, amprion, bkg)
        row.update(join_status=status, municipality_ags=ags, plant_kreis_ags=district)
        checks[status] += 1

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "qa_bayernwerk_rss_plant_join.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=sample[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(sample)
    valid = [row for row in sample if row["plant_kreis_ags"]]
    summary = {
        "sample_rows": len(sample), "sample_operation_ids": len({row["operation_id"] for row in sample}),
        "sample_nonempty_eeg_keys": len(keys), "min_start_local": min(row["started_local"] for row in sample),
        "max_start_local": max(row["started_local"] for row in sample),
        "status_counts": dict(checks), "matched_unique_eeg_keys": len({row["eeg_key"] for row in valid}),
        "matched_kreis": dict(sorted(Counter(row["plant_kreis_ags"] for row in valid).items())),
        "has_energy_mwh": False, "geography_role": "affected_plant_reported_2025_municipality",
        "master_rows_scanned": {"tennet": t_count, "amprion": a_count},
        "sources": {name: {"url": url, "sha256": hash_file(path)}
                    for name, url, path in (("bayernwerk_rss", RSS, args.rss),
                                            ("tennet_eeg_2025", TENN, args.tennet),
                                            ("amprion_eeg_2025", AMP, args.amprion),
                                            ("bkg_municipal_bridge", None, args.bkg))},
    }
    (args.output / "qa_bayernwerk_rss_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("bkg", "rss", "tennet", "amprion", "output"):
        p.add_argument(f"--{name}", type=Path, required=True)
    run(p.parse_args())
