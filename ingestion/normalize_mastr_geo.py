"""Verify MaStR ZIP members and extract the fields needed for Bavaria map marts."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import time
import zipfile

from mastr_archive import ZipRanges, sha256

UNIT_FIELDS = {
    "unit_id": "EinheitMastrNummer",
    "state_code": "Bundesland",
    "country_code": "Land",
    "gemeinde_ags": "Gemeindeschluessel",
    "operating_status": "EinheitBetriebsstatus",
    "system_status": "EinheitSystemstatus",
    "commissioned_on": "Inbetriebnahmedatum",
    "retired_on": "DatumEndgueltigeStilllegung",
    "net_kw": "Nettonennleistung",
    "gross_kw": "Bruttoleistung",
    "storage_asset_id": "SpeMastrNummer",
    "storage_type": "Technologie",
    "registry_district": "Landkreis",
}
ASSET_FIELDS = {
    "storage_asset_id": "MaStRNummer",
    "usable_kwh": "NutzbareSpeicherkapazitaet",
    "asset_status": "AnlageBetriebsstatus",
}
FORMAT = {
    "EinheitenSolar": ("EinheitSolar", "pv", UNIT_FIELDS),
    "EinheitenStromSpeicher": ("EinheitStromSpeicher", "storage", UNIT_FIELDS),
    "AnlagenStromSpeicher": ("AnlageStromSpeicher", "storage_asset", ASSET_FIELDS),
}
LEAVES = re.compile(r"<([A-Za-z0-9]+)>([^<]*)</\1>")


def extract_member(stream, family, output):
    tag, tech, fields = FORMAT[family]
    bom = stream.read(2)
    if bom not in (b"\xff\xfe", b"\xfe\xff"):
        raise ValueError(f"{family}: expected UTF-16 BOM")
    encoding = "utf-16-le" if bom == b"\xff\xfe" else "utf-16-be"
    marker = f"</{tag}>".encode(encoding)
    opener = f"<{tag}>".encode(encoding)
    state = "<Bundesland>1403</Bundesland>".encode(encoding)
    ags = "<Gemeindeschluessel>09".encode(encoding)
    values = Counter()
    trailing = b""
    with output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow((*fields, "technology"))
        while chunk := stream.read(4 * 1024 * 1024):
            *records, trailing = (trailing + chunk).split(marker)
            values["records_scanned"] += len(records)
            for record in records:
                if opener not in record:
                    raise ValueError(f"Malformed {tag} record")
                if tech != "storage_asset" and state not in record and ags not in record:
                    continue
                leaves = dict(LEAVES.findall(record.decode(encoding)))
                if not leaves.get(next(iter(fields.values()))):
                    raise ValueError(f"Missing identifier in {tag}")
                writer.writerow([leaves.get(field, "") for field in fields.values()] + [tech])
                values["records_written"] += 1
        if trailing.decode(encoding).strip() != f"</{family}>":
            raise ValueError(f"Unexpected closing XML for {family}")
    return dict(values)


def normalize(cache, output, wait):
    output.mkdir(parents=True, exist_ok=True)
    inventory = json.loads((cache / "inventory.json").read_text(encoding="utf-8"))
    tail = (cache / "zip_tail.bin").read_bytes()
    if sha256(tail) != inventory["zip_tail_sha256"]:
        raise ValueError("ZIP central directory checksum mismatch")
    initial = time.monotonic()
    checks = []
    pending = list(inventory["members"])
    while pending:
        for member in pending[:]:
            name = member["name"]
            compressed = cache / f"{name}.range"
            digest = compressed.with_suffix(".sha256")
            if not (compressed.is_file() and digest.is_file()):
                continue
            if not digest.stat().st_size:
                continue
            data = compressed.read_bytes()
            digest_actual = sha256(data)
            if (len(data) != member["end"] - member["offset"] + 1
                or digest.read_text(encoding="utf-8").strip() != digest_actual):
                raise ValueError(f"Cached range checksum/length mismatch for {name}")
            source = ZipRanges(inventory["archive_size_bytes"], tail, member["offset"], data)
            family = re.split(r"[_\.]", name, maxsplit=1)[0]
            with zipfile.ZipFile(source) as archive, archive.open(name) as stream:
                if family == "Katalogwerte":
                    raw = stream.read()
                    (output / name).write_bytes(raw)
                    counts = {}
                else:
                    path = output / f"{Path(name).stem}.csv"
                    staged = path.with_suffix(".staged")
                    counts = extract_member(stream, family, staged)
                    staged.replace(path)
            checks.append({"member": name, "compressed_range_sha256": digest_actual,
                           "archive_zip_crc32": f"{member['crc']:08x}", **counts})
            pending.remove(member)
            if (len(checks) % 10 == 0) or not pending:
                print(f"{output.name}: CRC verified {len(checks)}/{len(inventory['members'])}", flush=True)
        if pending:
            if time.monotonic() - initial > wait:
                raise TimeoutError(f"{len(pending)} MaStR members still unavailable")
            time.sleep(2)
    metadata = {k: v for k, v in inventory.items() if k != "members"}
    metadata["checks"] = sorted(checks, key=lambda x: x["member"])
    (output / "member_checks.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--wait", default=1500, type=int, help="Seconds to wait for unfinished downloads")
    args = parser.parse_args()
    normalize(args.cache, args.output, args.wait)
