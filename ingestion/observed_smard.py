"""Build and validate the local SMARD monthly comparison from the annual BI export."""

from collections import defaultdict
import csv
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import tempfile

from smard import BERLIN, midnight

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED = ROOT / "data/demo/observed/2026-vs-2025/monthly_summary.json"
SNAPSHOT = "observed_month_comparison.json"
MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December",
)
YEARS = (2025, 2026)
BASIS = {"smard_hourly", "mean_of_4_quarters", "mean_of_4_quarters_energy_charts"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def delivery_hours(year, month):
    first = midnight(date(year, month, 1))
    next_month = midnight(date(year + (month == 12), month % 12 + 1, 1))
    return {first + timedelta(hours=i) for i in range((next_month - first) // timedelta(hours=1))}


def observations(path, through_month):
    hours, recovery = defaultdict(dict), {}
    with path.open(newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            utc = datetime.fromisoformat(row["start_utc"]).replace(tzinfo=UTC)
            local = utc.astimezone(BERLIN)
            if local.year not in YEARS or local.month > through_month:
                continue
            basis = row["price_basis"]
            if row["resolution_minutes"] == "60":
                key_ = local.year, local.month
                if utc in hours[key_] or basis not in BASIS or not row["price_eur_mwh"]:
                    raise ValueError(f"Unexpected hourly observation: {utc}, {basis}.")
                hours[key_][utc] = (Decimal(row["price_eur_mwh"]), basis.endswith("_energy_charts"))
            elif row["resolution_minutes"] == "15" and basis.endswith("_energy_charts"):
                if utc in recovery:
                    raise ValueError(f"Duplicate recovered quarter: {utc}.")
                recovery[utc] = Decimal(row["price_eur_mwh"])
    return hours, recovery


def verify_recovery(metadata, archive, hours, quarters):
    if digest(archive) != metadata["sha256"]:
        raise ValueError("Fraunhofer archive does not match the BI manifest.")
    payload = read(archive)
    if "Bundesnetzagentur | SMARD.de" not in payload["license_info"]:
        raise ValueError("The archive does not identify SMARD as the source.")
    recovery_dates = set(metadata["recovered_delivery_dates"])
    archived = {
        instant: Decimal(str(value))
        for stamp, value in zip(payload["unix_seconds"], payload["price"], strict=True)
        if (instant := datetime.fromtimestamp(stamp, UTC)).astimezone(BERLIN).date().isoformat() in recovery_dates
    }
    flagged = {instant for window in hours.values() for instant, (_, recovered) in window.items() if recovered}
    quarter_hours = {
        utc: {utc + timedelta(minutes=15 * offset) for offset in range(4)} for utc in flagged
    }
    if (recovery_dates != {"2026-11-21"} or len(flagged) != 24
            or len(quarters) != 4 * len(flagged) or len(quarters) != metadata["recovered_native_intervals"]
            or quarters != archived or any(value <= 0 for value in quarters.values())
            or {quarter for values in quarter_hours.values() for quarter in values} != set(quarters)
            or metadata["matching_overlapping_intervals"] != 192):
        raise ValueError("Unexpected coverage or provenance for the recovered November prices.")
    return len(flagged)


def compare(bi, archive_dir, through_month, previous_path, *, synthetic=False):
    prices = bi / "day_ahead_intervals.csv"
    manifest = read(bi / "bi_manifest.json")
    details = manifest.get("price_explorer", {})
    through = {11: "2026-11-30", 12: "2026-12-31"}[through_month]
    csv_sha256 = digest(prices)
    cutoff = details.get("delivery_through")
    status = "synthetic" if synthetic else "historical"
    if (details.get("data_status", manifest.get("data_status")) != status
            or (cutoff and cutoff < through) or csv_sha256 != manifest["sha256"][prices.name]):
        raise ValueError(f"Use a verified {status} BI release through {through}.")
    hours, recovered_quarters = observations(prices, through_month)
    rows = monthly_rows(hours, through_month)
    shared = {"data_status": status, "bidding_zone": "DE–LU", "time_zone": "Europe/Berlin",
              "through": through, "price_csv_sha256": csv_sha256, "rows": rows}
    if synthetic:
        for row in rows:
            row.update(direct_2025=None, direct_2026=None, recovered_2026=None, verified_2026=None)
        return shared
    recovery = details.get("recovery")
    if recovery:
        recovered_hours = verify_recovery(recovery, archive_dir / recovery["source_file"], hours, recovered_quarters)
        recovery_note = (
            f"On 21 Nov 2026 the direct SMARD export omitted {len(recovered_quarters)} quarter-hour prices "
            f"({recovered_hours} hours). Fraunhofer Energy-Charts supplied the archived SMARD prices. "
            f"All were positive. The {recovery['matching_overlapping_intervals']} overlapping quarter-hour prices "
            "on 20 and 22 Nov agreed with the direct SMARD export."
        )
        recovery = {**recovery, "recovered_hours": recovered_hours}
    else:
        if through_month != 12 or recovered_quarters or any(flag for window in hours.values() for _, flag in window.values()):
            raise ValueError("The source manifest is missing Fraunhofer recovery metadata.")
        previous = read(previous_path)
        audit_rows = [row for row in previous["rows"] if row["month_order"] == 11]
        if (previous["data_status"] != "historical" or len(audit_rows) != 1
                or (audit_rows[0]["recovered_2026"] != 24 and not previous.get("recovery"))
                or "Fraunhofer Energy-Charts" not in previous["recovery_note"]):
            raise ValueError("Expected the verified November recovery audit.")
        recovery = previous.get("recovery", {"recovered_delivery_dates": ["2026-11-21"], "recovered_hours": 24})
        # Keep the original incident note even if a later SMARD export fills the gap.
        prefix = "Current annual prices are direct SMARD. Earlier export incident: "
        recovery_note = prefix + previous["recovery_note"].removeprefix(prefix)

    return {**shared, "recovery_note": recovery_note, "recovery": recovery}


def save_snapshot(path, snapshot):
    payload = (json.dumps(snapshot, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if path.exists() and path.read_bytes() == payload:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(payload)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def monthly_rows(hours, through_month, *, from_month=1):
    rows = []
    for month, label in enumerate(MONTHS[from_month - 1:through_month], start=from_month):
        row = {"month_order": month, "month": label}
        for year in YEARS:
            expected_hours = delivery_hours(year, month)
            expected = len(expected_hours)
            delivery = hours.get((year, month), {})
            if ((set(delivery) != expected_hours)
                    or ("expected_hours" in row and row["expected_hours"] != expected)):
                raise ValueError(f"Unexpected delivery-hour coverage for {year}-{month:02d}.")
            row["expected_hours"] = expected
            recovered = sum(flag for _, flag in delivery.values())
            if year == 2025 and recovered:
                raise ValueError("The 2025 comparison requires direct SMARD coverage.")
            row[f"direct_{year}"] = len(delivery) - recovered
            row[f"negative_{year}"] = sum(price < 0 for price, _ in delivery.values())
            if year == 2026:
                row["recovered_2026"] = recovered
                row["verified_2026"] = len(delivery)
        row["negative_delta"] = row["negative_2026"] - row["negative_2025"]
        rows.append(row)
    return rows
