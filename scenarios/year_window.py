"""Calendar and evaluation windows for the 2026 scenario update."""

from datetime import datetime, UTC
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
BASE_PERIODS = {"stress": [2022], "calibration": [2023], "evaluation": [2024, 2025]}
DEFAULT_END_YEAR = 2025
YEAR_CLOSE = 2026


def start_of_year(year):
    return datetime(year, 1, 1, tzinfo=BERLIN).astimezone(UTC)


def hours_in_year(year):
    return (start_of_year(year + 1) - start_of_year(year)).days * 24


def scenario_window(config, through_year):
    if config["periods"] != BASE_PERIODS or through_year not in (DEFAULT_END_YEAR, YEAR_CLOSE):
        raise ValueError("Keep the 2023 calibration and 2024–2025 evaluation. Use --through-year 2026 for the holdout.")
    periods = dict(BASE_PERIODS)
    if through_year == YEAR_CLOSE:
        periods["holdout"] = [YEAR_CLOSE]
    roles = {year: role for role, years in periods.items() for year in years}
    return periods, roles, {year: hours_in_year(year) for year in roles}


def day_durations(years):
    return {23: len(years), 24: sum(years.values()) // 24 - 2 * len(years), 25: len(years)}
