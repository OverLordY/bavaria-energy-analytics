"""Download monthly CSV exports from the public Netztransparenz Redispatch form."""

import argparse
import calendar
import os
import subprocess
import tempfile
from email.parser import BytesParser
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import date, datetime, timezone
import hashlib
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from io import StringIO
import json
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPCookieProcessor, Request

URL = "https://www.netztransparenz.de/de-de/Systemdienstleistungen/Betriebsfuehrung/Redispatch"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
COLUMNS = ("BEGINN_DATUM", "BEGINN_UHRZEIT", "ZEITZONE_VON", "ENDE_DATUM", "ENDE_UHRZEIT",
           "ZEITZONE_BIS", "GRUND_DER_MASSNAHME", "RICHTUNG", "MITTLERE_LEISTUNG_MW",
           "MAXIMALE_LEISTUNG_MW", "GESAMTE_ARBEIT_MWH", "ANWEISENDER_UENB", "ANFORDERNDER_UENB",
           "BETROFFENE_ANLAGE", "PRIMAERENERGIEART")


class ExportForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_form = False
        self.fields = {}
        self.buttons = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "form" and attrs.get("id") == "Form":
            self.in_form = True
        if not self.in_form or "name" not in attrs or "disabled" in attrs:
            return
        if tag == "button" and attrs["name"].endswith("$DownloadCSVButton"):
            self.buttons.append(attrs["name"])
        if tag == "input" and (attrs.get("type") not in
                              ("submit", "image", "button", "file", "checkbox", "radio")
                              or "checked" in attrs):
            self.fields[attrs["name"]] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False


class SystemClient:
    """Use Windows curl with system CA validation and one cookie jar per form."""
    def __init__(self, folder):
        self.jar = str(Path(folder) / "cookies")
        self.headers = Path(folder) / "response.headers"

    def open(self, request, timeout):
        if request.full_url != URL:
            raise ValueError("Unexpected export URL")
        cmd = ["curl.exe", "--disable", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
               "--max-time", str(timeout), "-b", self.jar, "-c", self.jar, "-D", str(self.headers)]
        for key, value in request.header_items():
            cmd.extend(["-H", key + ": " + value])
        if request.data:
            cmd.extend(["--data-binary", "@-"])
        result = subprocess.run(cmd + [URL], input=request.data, capture_output=True)
        if result.returncode:
            raise OSError(result.stderr.decode(errors="replace")[:250])
        response = BytesIO(result.stdout)
        last = self.headers.read_bytes().strip().split(b"HTTP/")[-1]
        response.headers = BytesParser().parsebytes(last.split(b"\n", 1)[1])
        return response


def fetch_csv(first, last):
    if os.name == "nt":
        with tempfile.TemporaryDirectory() as folder:
            return fetch_with(SystemClient(folder), first, last)
    return fetch_with(build_opener(HTTPCookieProcessor(CookieJar())), first, last)


def fetch_with(opener, first, last):
    headers = {"User-Agent": USER_AGENT, "Cache-Control": "no-cache"}
    with opener.open(Request(URL, headers=headers), timeout=55) as response:
        html = response.read().decode("utf-8-sig")
    form = ExportForm()
    form.feed(html)
    if not form.buttons:
        raise ValueError("CSV export control absent")
    button = form.buttons[0]
    prefix = button.removesuffix("DownloadCSVButton")
    for field, selected in (("FromDatePicker", first), ("ToDatePicker", last)):
        key = prefix + field
        limits_key = key.replace("$", "_") + "_calendar_AD"
        limits = json.loads(form.fields[limits_key])
        minimum, maximum = (date(*limits[n]) for n in (0, 1))
        if not minimum <= selected <= maximum:
            raise ValueError(f"{selected} is outside form range {minimum} to {maximum}")
        iso = selected.isoformat()
        display = selected.strftime("%d.%m.%Y")
        state = {"enabled": True, "emptyMessage": "", "validationText": iso + "-00-00-00",
                 "valueAsString": iso + "-00-00-00", "minDateStr": minimum.isoformat() + "-00-00-00",
                 "maxDateStr": maximum.isoformat() + "-00-00-00", "lastSetTextBoxValue": display}
        form.fields[key] = iso
        form.fields[key + "$dateInput"] = display
        form.fields[key.replace("$", "_") + "_dateInput_ClientState"] = json.dumps(state)
        form.fields[key.replace("$", "_") + "_ClientState"] = json.dumps({
            "minDateStr": state["minDateStr"], "maxDateStr": state["maxDateStr"],
            "selectedDate": state["valueAsString"],
        })
    form.fields["__EVENTTARGET"] = button
    form.fields["__EVENTARGUMENT"] = ""
    headers.update({"Referer": URL, "Content-Type": "application/x-www-form-urlencoded"})
    with opener.open(Request(URL, data=urlencode(form.fields).encode(), headers=headers), timeout=100) as response:
        raw = response.read()
        content_type = response.headers.get("Content-Type", "")
        http_date = response.headers.get("Date")
        disposition = response.headers.get("Content-Disposition")
    if "text/csv" not in content_type.lower():
        raise ValueError(f"CSV expected, got {content_type}")
    data = csv.reader(StringIO(raw.decode("utf-8-sig")), delimiter=";")
    if tuple(next(data, [])) != COLUMNS:
        raise ValueError("Export schema differs from the verified Redispatch columns")
    count = 0
    for row in data:
        if len(row) != len(COLUMNS):
            raise ValueError(f"Invalid record length at CSV line {data.line_num}")
        start = datetime.strptime(row[0], "%d.%m.%Y").date()
        if not first <= start <= last:
            raise ValueError(f"Source returned event start {start} outside requested window")
        count += 1
    return raw, {"http_date": http_date, "content_type": content_type, "content_disposition": disposition,
                 "rows": count}


def download_month(first, last, folder):
    name = f"netztransparenz_{first:%Y-%m}.csv"
    path, meta_path = folder / name, folder / f"{first:%Y-%m}.json"
    if path.exists() and meta_path.exists():
        saved = json.loads(meta_path.read_text(encoding="utf-8"))
        if (saved["requested_end"] == last.isoformat()
            and saved["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()):
            return saved
    for attempt in range(3):
        try:
            raw, response = fetch_csv(first, last)
            status = "source_csv" if response["rows"] else "header_only"
            result = {"source": URL, "route": "public_csv_form", "month": first.strftime("%Y-%m"),
                      "requested_start": first.isoformat(), "requested_end": last.isoformat(),
                      "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "path": name,
                      "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "status": status, **response}
            path.write_bytes(raw)
            meta_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            return result
        except (OSError, ValueError) as err:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def download(folder, as_of, start_year, workers):
    folder.mkdir(parents=True, exist_ok=True)
    windows = []
    for year in range(start_year, as_of.year + 1):
        for month in range(1, 13):
            first = date(year, month, 1)
            if first > as_of:
                continue
            last = date(year, month, calendar.monthrange(year, month)[1])
            windows.append((first, min(last, as_of)))
    failures = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_month, first, last, folder): first for first, last in windows}
        for future in as_completed(futures):
            try:
                result = future.result()
                print(f"{result['month']}: {result['rows']:,} rows ({result['status']})", flush=True)
            except Exception as err:
                failure = f"{futures[future]:%Y-%m}: {err}"
                failures.append(failure)
                print(failure, flush=True)
    if failures:
        raise RuntimeError(f"Failed monthly exports: {failures}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--start-year", type=int, default=2024)
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=3)
    args = parser.parse_args()
    download(args.output, args.as_of, args.start_year, args.workers)
