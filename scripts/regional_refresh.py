"""Regional refresh for the 2026 close. Keep immutable source vintages outside release folders."""
import argparse
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
import csv
import json
import re
import sys
import tempfile
from urllib.request import urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ingestion"))
import build_bavaria_geo as geo
import build_redispatch as rd
import download_redispatch as tso
import mastr_archive
import normalize_mastr_geo

LOCAL = ROOT / "data/local"
BASE = "2026-12-02"
END = date(2026, 12, 31)
BKG = LOCAL / "geo/sources" / BASE
OLD = {name: LOCAL / name / BASE for name in ("geo", "redispatch")}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf8", delete=False) as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, default=str)
    Path(f.name).replace(path)


def archive(html, today):
    pattern = r'https://download\.marktstammdatenregister\.de/(?:Stichtag/)?Gesamtdatenexport_(\d{8})_[\d.]+\.zip'
    entries = [(datetime.strptime(m[1], "%Y%m%d").date(), m[0]) for m in re.finditer(pattern, html)]
    eligible = [(day, link) for day, link in entries if min(END,today) <= day <= today]
    if not eligible:
        raise ValueError("No current dated MaStR archive")
    # Prefer the nearest year-end vintage over a later operating-stock snapshot.
    return min(eligible)


def geodata(work, today):
    with urlopen(geo.MASTR_PRODUCT, timeout=40) as response:
        day, url = archive(response.read().decode("utf8"), today)
    cache = work / "mastr" / str(day)
    for part, family in (("assets","storage-assets"), ("units","units")):
        folder = cache / (part+"-cache")
        mastr_archive.download(url, folder, 2, family)
        normalize_mastr_geo.normalize(folder, cache / part, 0)
    return build_geo(work, day)


def build_geo(work, day):
    cache = work / "mastr" / str(day)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        target = Path(tmp) / "geo"
        geo.build(SimpleNamespace(output=target, as_of=day, boundary_as_of=date(2025,1,1),
            bkg=BKG/"bkg", units=cache/"units", assets=cache/"assets", reference_date=BASE,
            rural=BKG/"rural/qa_lichtenfels_public_grid.json", rural_rows=BKG/"rural/rural_rows.json"))
        target.rename(work / "geo")
    return work / "geo"


def redispatch(work, today):
    cutoff = min(END, today)
    raw = work / "raw"
    tso.download(raw/"netztransparenz", cutoff, 2024, 2)
    with urlopen(rd.SMARD_DATA, timeout=60) as response:
        payload = response.read()
    path = raw/"smard_charts.csv"
    path.write_bytes(payload)
    rows = rd.smard_rows(path, cutoff)
    if any(row["series_id"] == "s-nepm_re_eb-1-1" for row in rows):
        with urlopen(rd.SMARD_RENEWABLES, timeout=45) as response:
            html = response.read().decode("utf8")
        (raw/"smard_labels.html").write_text(html, encoding="utf8")
        for suffix, title in [("1","by network operator type"), ("2","by cause")]:
            marker = '.set_data("s-nepm_re_eb-1-'+suffix+'")'
            if marker not in html:
                raise ValueError('Missing SMARD chart identifier')
            block = html.split(marker,1)[1].split('</script>')[0]
            if title not in block or "GWh" not in block or not re.search(r'series:\s*\[\s*".bertragungsnetz(?:betreiber)?",\s*"Verteilernetz(?:betreiber)?"', block):
                raise ValueError("Review SMARD national chart metadata")
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        target = Path(tmp) / "redispatch"
        rd.build(SimpleNamespace(raw=raw/"netztransparenz", smard=path, output=target, as_of=cutoff,
            bridge=ROOT/"ingestion/redispatch_plant_bridge.csv", registry=OLD["redispatch"]/"raw/kraftwerksliste.csv",
            bkg=OLD["geo"]/"bkg_gemeinde_kreis.csv"))
        target.rename(work / "redispatch")
    return work / "redispatch"


def verify_folder(kind, folder):
    header = "manifest.json" if kind == "geo" else "release_manifest.json"
    manifest = read(folder / header)
    needed = ({"bavaria_geo.duckdb", "bavaria_kreise.geojson", "kreis_capacity.csv",
               "kreis_additions_2022_2026.csv"} if kind == "geo" else
              {"redispatch.duckdb", "monthly_coverage.csv", "smard_official_monthly.csv"})
    if not needed <= manifest["files"].keys():
        raise ValueError(f"{kind}: missing inventory")
    for name in needed:
        if rd.checksum(folder/name) != manifest["files"][name]["sha256"]:
            raise ValueError(f"{kind}: changed {name}")
    return manifest


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def revisions(kind, before, after):
    """Compare like-for-like logical keys, including withdrawals and blanks."""
    from decimal import Decimal
    if kind == "geo":
        fields = ("pv_units", "battery_units", "pv_gross_mwp", "battery_net_mw", "battery_usable_mwh")
        specs = [("kreis_capacity.csv", ("kreis_ags",), fields),
                 ("kreis_additions_2022_2026.csv", ("kreis_ags", "data_year"), fields)]
    else:
        specs = [
            ("smard_official_monthly.csv", ("region","breakdown","direction","category","publication_month"),
             ("published_gwh",)),
            ("monthly_coverage.csv", ("publication_month",), ("published_rows","source_sha256","requested_to")),
        ]
    def index(path, keys):
        data = {}
        for row in records(path):
            key = tuple(row[k] for k in keys)
            if key in data:
                raise ValueError(f"Duplicate observation {key}")
            data[key] = row
        return data

    changes = []
    for filename, keys, fields in specs:
        left, right = (index(p / filename, keys) for p in (before, after))
        for key in sorted(left.keys() | right.keys()):
            old, new = left.get(key, {}), right.get(key, {})
            for field in fields:
                a, b = old.get(field), new.get(field)
                if a == b or (field not in ("source_sha256","requested_to") and a and b and Decimal(a)==Decimal(b)):
                    continue
                change = "new" if not old else "removed" if not new else "revised"
                if filename=="monthly_coverage.csv" and old and new and old["requested_to"] != new["requested_to"]:
                    change = "window_changed"
                if kind=="geo" and filename=="kreis_capacity.csv":
                    change = "snapshot_change"
                changes.append(dict(table=filename, key=dict(zip(keys,key)), field=field,
                                    old=a, new=b, change=change))
    return changes


def refresh(work, today, explicit=None, previous=None):
    """Never use the old release as an implicit fallback after a failed download."""
    work.mkdir(parents=True, exist_ok=True)
    explicit, previous = explicit or {}, previous or {}
    result = {"as_of": str(today), "status":"ready", "sources":{}}
    for kind, build in (("redispatch", redispatch), ("geo", geodata)):
        try:
            path = explicit.get(kind) or work / kind
            if not path.exists() and not explicit.get(kind):
                path = build(work,today)
            path = path.resolve()
            manifest = verify_folder(kind,path)
            stamp = manifest["mastr_as_of" if kind=="geo" else "release_as_of"]
            day = date.fromisoformat(stamp)
            if not min(today,END) <= day <= today or (kind=="redispatch" and day>END):
                raise ValueError(f"Unexpected {kind} cutoff {day}")
            old = Path(previous.get(kind,OLD[kind]))
            if old.resolve() == path:
                old = OLD[kind]
            verify_folder(kind, old)
            changes = revisions(kind,old,path)
            report = work / (kind+"_changes.json")
            write(report,dict(previous=str(old), current=str(path), changes=changes))
            source = dict(status="ready", path=str(path), cutoff=stamp,
                          changes=len(changes), report=str(report))
            if kind=="redispatch":
                pv = [row for row in records(path/"smard_official_monthly.csv")
                      if row["region"]=="DE-BY" and row["direction"]=="decrease"
                      and row["category"]=="solar_pv" and row["published_gwh"].strip()]
                months = {row["publication_month"] for row in pv}
                required = {f"{y}-{m:02d}" for y in range(2024,2027) for m in range(1,13)}
                coverage = records(path/"monthly_coverage.csv")
                whole = {row["publication_month"] for row in coverage
                         if row["source_status"]=="source_csv" and row["calendar_window"]=="whole_month"}
                source.update(smard_through=max(months), missing_months=sorted(required-months),
                              incomplete_tso=sorted(required-whole))
                if required-months or required-whole:
                    result["status"]="partial"
            result["sources"][kind] = source
        except Exception as exc:
            result["sources"][kind] = dict(status="retry_needed", reason=str(exc)[:600])
    if any(item["status"]!="ready" for item in result["sources"].values()):
        result["status"]="retry_needed"
    write(work/"regional_status.json",result)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    today=datetime.now(ZoneInfo("Europe/Berlin")).date()
    report=refresh(args.output or LOCAL/"regional-refresh"/str(today), today)
    print(json.dumps(report,indent=2))
    sys.exit(1 if report["status"]=="retry_needed" else 0)
