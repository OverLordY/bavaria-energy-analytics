"""Read the pinned shared marts and calculate ratios at the selected grain."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import os


PROJECT = Path(__file__).resolve().parents[1]
RELEASE = "2026-12-02"
QUARTER_MANIFEST = "quarter_manifest.json"
QUARTER_DRIVERS = "price-drivers/price_driver_manifest.json"
QUARTER_HOURS = "price-drivers/price_driver_hours.csv"
QUARTER_DAILY = "price-drivers/quarterly_daily.csv"
QUARTER_CALENDAR = "price-drivers/price_driver_month_hour.csv"


@dataclass(frozen=True)
class Release:
    root: Path
    version: str = RELEASE
    manifest_digest: str = ""

    def path(self, module, name):
        return self.root / module / self.version / name

    def read(self, module, name):
        path = self.path(module, name)
        if path.suffix == ".csv":
            import pandas as pd
            return pd.read_csv(path, dtype={"kreis_ags": "string"})
        return json.loads(path.read_text(encoding="utf-8-sig"))


def current_release():
    local = os.environ.get("BAVARIA_DATA_ROOT")
    root = Path(local).resolve() if local else PROJECT / "data" / "local"
    version = os.environ.get("BAVARIA_RELEASE", RELEASE)
    if not version or Path(version).name != version or version in {".", ".."}:
        raise ValueError("BAVARIA_RELEASE must be a release directory name")
    manifest = root / "bi" / version / "bi_manifest.json"
    # The release label stays fixed when Community Cloud pulls an updated demo.
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else ""
    return Release(root, version=version, manifest_digest=digest)


def ratio(num, denom):
    return float(num / denom) if denom else None


def quarterly_daily(hours):
    rows = hours.assign(residual_gw=hours.demand_gw - hours.pv_gw - hours.wind_gw)
    return rows.groupby(["delivery_year", "delivery_date"], as_index=False)[["ghi_wm2", "residual_gw"]].mean()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def checked_quarter_artifact(root, path, hashes):
    artifact = root / path
    with artifact.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != hashes.get(path):
            raise ValueError(f"{artifact.name} does not match the quarterly manifest.")
    return artifact


def market_metrics(rows):
    hours = float(rows.priced_hours.sum())
    neg = float(rows.negative_hours.sum())
    return {
        "negative_hours": neg,
        "negative_share": ratio(neg, hours),
        "average_price": ratio(rows.price_time_integral.sum(), hours),
        "capture_price": ratio(rows.pv_revenue_proxy_eur.sum(), rows.priced_pv_mwh.sum()),
        "priced_hours": hours,
        "expected_hours": float(rows.expected_hours.sum()),
    }


def district_metrics(rows):
    return {
        "districts": rows.kreis_ags.nunique(),
        "pv_mwp": float(rows.pv_gross_mwp.sum()),
        "battery_mw": float(rows.battery_net_mw.sum()),
        "battery_mwh": float(rows.battery_usable_mwh.sum()),
    }


def bankability_metrics(rows):
    return {
        "pv_operating": float(rows.pv_only_operating_eur.mean()),
        "hybrid_operating": float(rows.hybrid_operating_eur.mean()),
        "operating_delta": float(rows.delta_operating_eur.mean()),
        "capital_recovery": float(rows.battery_capital_recovery_eur.mean()),
        "after_capital_delta": float(rows.delta_after_capital_recovery_eur.mean()),
    }


def procurement_metrics(rows, period):
    selected = rows.loc[rows.period_id == period].copy()
    if not selected.scenario.is_unique or len(selected) != 3:
        raise ValueError(f"Expected three distinct strategies for {period}")
    selected["computed_eur_mwh"] = selected.comparison_cost_eur / selected.demand_mwh
    selected["computed_hedged_share"] = selected.ppa_mwh / selected.demand_mwh
    return selected.set_index("scenario").loc[["spot", "ppa", "spot_flex"]].reset_index()
