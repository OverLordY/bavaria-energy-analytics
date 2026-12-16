"""Display the latest verified 2026 versus 2025 release in local Streamlit."""

from calendar import month_abbr
from datetime import date
import hashlib
import json
import os
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from data import PROJECT
from observed_month_comparison import render_observed_months

MANIFEST = "year_close_manifest.json"
FINDINGS = "findings_2025_2026.md"
MARKET = "history/quality_summary.json"
THROUGH = "2026-12-31"
YEARS = ("2025", "2026")
HOUR_COUNTS = dict.fromkeys(YEARS, 8760)
INTERVALS = {"60": 43824, "15": 43876}
RELEASE_PRIORITY = {
    ("historical", "full"): 4, ("historical", "quarterly_baseline"): 3,
    ("synthetic", "full"): 2, ("synthetic", "quarterly_baseline"): 1,
}


def checked_text(root, name, hashes):
    content = (root / name).read_bytes()
    if hashlib.sha256(content).hexdigest() != hashes.get(name):
        raise ValueError(f"{name} does not match the annual manifest.")
    return content.decode("utf-8-sig")


def load_annual(root, manifest):
    from release_guard import verify_release
    compact = (root.resolve() == (PROJECT / "data/demo/annual/2026-vs-2025").resolve()
               and manifest["data_status"] == "synthetic")
    if not compact and verify_release(root, manifest["data_status"]) != manifest:
        raise ValueError("Release changed during selection")
    if (manifest["market_intervals"] != INTERVALS
            or manifest["hourly_extensions_through"] != THROUGH
            or manifest["forchheim_weather_hours"] != HOUR_COUNTS
            or manifest["price_driver_hours"] != HOUR_COUNTS):
        raise ValueError("The annual release must contain complete 2025 and 2026 comparisons.")
    status, release = manifest["data_status"], manifest["release"]
    hashes = manifest["sha256"]
    quality = json.loads(checked_text(root, MARKET, hashes))
    bi = json.loads(checked_text(root, f"bi/{release}/bi_manifest.json", hashes))
    if (quality["mode"] != ("synthetic" if status == "synthetic" else "history")
            or bi["data_status"] != status or bi["release"] != release
            or quality["end_local_exclusive"] != "2027-01-01"
            or quality["modeled_intervals"] != INTERVALS):
        raise ValueError("The annual data type or market coverage does not match the manifest.")
    market = {(row["market_year"], row["resolution_minutes"]): row for row in quality["annual"]}
    for key, expected in {(2025, 60): 8760, (2026, 60): 8760, (2025, 15): 8836, (2026, 15): 35040}.items():
        row = market[key]
        if row["expected_intervals"] != expected or row["priced_intervals"] != expected:
            raise ValueError(f"Missing annual prices for {key[0]} at {key[1]} minutes.")

    month_rows = {row["market_month"]: row for row in quality["monthly"] if row["resolution_minutes"] == 60}
    monthly = pd.DataFrame([month_rows[f"{year}-{month:02d}"] for year in YEARS for month in range(1, 13)])
    if (not monthly.priced_intervals.eq(monthly.expected_intervals).all()
            or monthly.groupby(monthly.market_month.str[:4]).priced_intervals.sum().to_dict() != HOUR_COUNTS
            or monthly.groupby(monthly.market_month.str[:4]).negative_hours.sum().to_dict()
            != {year: market[int(year), 60]["negative_hours"] for year in YEARS}):
        raise ValueError("Monthly negative-price coverage does not reconcile with the annual totals.")
    return checked_text(root, FINDINGS, hashes), monthly


def select_annual(local, *, annual_root=None, release_roots=(), data_status=None):
    roots = ("year-close", "year-close-automation-rehearsal", "year-close-rehearsal")
    parents = set(release_roots)
    if local is not None:
        parents.update(local / parent for parent in roots)
    paths = ([Path(annual_root).resolve() / MANIFEST] if annual_root else
             sorted({path for parent in parents for path in parent.glob(f"*/{MANIFEST}")}))
    candidates, errors = [], []
    for path in paths:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8-sig"))
            status, version = manifest["data_status"], manifest["release"]
            if data_status and status != data_status:
                continue
            scope = manifest.get("release_scope", "full")
            rank = RELEASE_PRIORITY[status, scope]
            released = date.fromisoformat(version)
            if released < date(2027, 1, 1) or released.isoformat() != version:
                raise ValueError("Expected an ISO release date on or after year close.")
            candidates.append((rank, released, path, manifest))
        except (OSError, KeyError, TypeError, ValueError) as error:
            errors.append(f"{path.parent.name}: {error}")
    for _, _, path, manifest in sorted(candidates, key=lambda row: row[:3], reverse=True):
        try:
            return (path.parent, manifest, *load_annual(path.parent, manifest)), errors
        except (OSError, KeyError, TypeError, ValueError) as error:
            errors.append(f"{path.parent.name}: {error}")
    return None, errors


def available_annual(local):
    selected, errors = select_annual(local, annual_root=os.environ.get("BAVARIA_ANNUAL_ROOT"))
    return (selected[1:] if selected else None), errors


def monthly_negative_prices(monthly, show_chart):
    rows = monthly.assign(
        year=monthly.market_month.str[:4],
        month=monthly.market_month.str[5:].astype(int).map(dict(enumerate(month_abbr))),
    )
    base = alt.Chart(rows).mark_bar(cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
        x=alt.X("month:N", sort=list(month_abbr)[1:], title=None),
        xOffset=alt.XOffset("year:N"),
        y=alt.Y("negative_hours:Q", title="Negative-price hours", axis=alt.Axis(tickMinStep=1)),
        color=alt.Color("year:N", title="Delivery year",
                        scale=alt.Scale(domain=list(YEARS), range=["#416E91", "#09766A"])),
        tooltip=[alt.Tooltip("market_month:N", title="Delivery month"),
                 alt.Tooltip("negative_hours:Q", title="Negative-price hours", format=".0f"),
                 alt.Tooltip("priced_intervals:Q", title="Priced hours", format=",d")],
    )
    show_chart(base, 265)


def render_annual_comparison(show_chart):
    st.header("2026 vs 2025")
    render_observed_months(show_chart)
    comparison, errors = available_annual(PROJECT / "data/local")
    if errors:
        st.warning("An annual release could not be verified. " + errors[0])
    if comparison is None:
        st.info("No verified annual comparison is available yet. See the 2026 close instructions.")
        return
    manifest, findings, monthly = comparison
    if manifest["data_status"] == "synthetic":
        st.info("Synthetic demonstration. Prices, irradiance and scenario results use generated data.")
    elif manifest.get("release_scope") == "quarterly_baseline":
        st.info("Historical market and Forchheim data. The full annual scenario release is pending.")
    else:
        st.success("Historical annual release. Battery and procurement results are modelled scenarios.")
    st.caption(f"Release {manifest['release']} · 01 Jan 2025–31 Dec 2026 · Europe/Berlin · 8,760 hourly prices per year")
    findings = findings.removeprefix("### 2026 full-year results vs 2025").lstrip()
    findings = findings.removeprefix("**Synthetic rehearsal.** These figures use generated inputs.").lstrip()
    st.markdown(findings)
    st.subheader("Monthly negative-price hours")
    monthly_negative_prices(monthly, show_chart)
    st.caption("Hours count when the hourly day-ahead price for Germany–Luxembourg was below zero.")
