"""Render the two screening charts from a completed bankability release."""

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator, StrMethodFormatter

NAVY = "#18364a"
TEAL = "#007f72"
RED = "#b54b3a"
GREY = "#536675"
LINE = "#dbe5e9"
BACKGROUND = "#f8fbfc"


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def signed(value):
    return f"{value:+.1f}".replace("-", "−")


def waterfall(folder):
    result = read_rows(folder / "evaluation_2024_2025.csv")[0]
    revenue = float(result["annual_mean_battery_revenue_eur"]) / 1000
    displaced = float(result["annual_mean_delta_direct_pv_revenue_eur"]) / 1000
    wear = -float(result["annual_mean_battery_wear_eur"]) / 1000
    opex = -float(result["annual_mean_battery_fixed_opex_eur"]) / 1000
    operating = float(result["annual_mean_delta_operating_eur"]) / 1000
    recovery = -float(result["annual_mean_battery_capital_recovery_eur"]) / 1000
    net = float(result["annual_mean_delta_after_capital_recovery_eur"]) / 1000
    starts = [0, revenue, revenue + displaced, revenue + displaced + wear, 0, operating, 0]
    steps = [revenue, displaced, wear, opex, operating, recovery, net]
    labels = ["Battery\nsales", "PV sales\nforegone", "Battery\nwear", "Battery\nfixed OPEX",
              "Operating\ndelta", "Annual battery\ncapital recovery", "Delta after\ncapital recovery"]

    fig, ax = plt.subplots(figsize=(11.2, 5.3), layout="constrained")
    fig.suptitle("A battery lifts operating cash flow but falls short of its capital cost",
                 x=0.07, ha="left", fontsize=17, fontweight="bold", color=NAVY)
    ax.set_title("PV + battery minus PV only  /  2024–2025 test years averaged  /  € thousands per year",
                 loc="left", color=GREY, fontsize=11, pad=12)
    for i, (start, step) in enumerate(zip(starts, steps)):
        end = start + step
        is_total = i in (4, 6)
        color = NAVY if is_total else (TEAL if step >= 0 else RED)
        ax.bar(i, abs(step), bottom=min(start, end), width=0.62, color=color, zorder=3)
        if i in (0, 1, 2, 3, 5):
            ax.hlines(end, i + 0.31, i + 0.69, color=GREY, linewidth=1.1, zorder=4)
        if i in (5, 6):
            ax.annotate(signed(step), (i, end), xytext=(0, -6), textcoords="offset points",
                        ha="center", va="top", fontsize=10, color=NAVY, fontweight="bold")
        else:
            ax.annotate(signed(step), (i, max(start, end)), xytext=(0, 5), textcoords="offset points",
                        ha="center", va="bottom", fontsize=10, color=NAVY, fontweight="bold")

    ax.set_xticks(range(len(labels)), labels)
    ax.set_ylim(-230, 115)
    ax.yaxis.set_major_locator(MultipleLocator(50))
    style(ax, "y")
    ax.axhline(0, color=GREY, linewidth=0.9)
    fig.savefig(folder / "cash_flow_waterfall.png", dpi=170, facecolor=BACKGROUND)
    plt.close(fig)


def style(ax, grid_axis):
    ax.set_facecolor(BACKGROUND)
    ax.set_axisbelow(True)
    ax.grid(axis=grid_axis, color=LINE, linewidth=0.9)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.tick_params(axis="both", length=0, pad=8, labelcolor=GREY)
    ax.tick_params(axis=grid_axis, labelsize=9)


def sensitivity(folder):
    rows = read_rows(folder / "sensitivity_2024_2025.csv")
    key = "average_annual_after_capital_delta_eur"
    baseline = float(rows[0][key]) / 1000
    labels = {
        "Battery CAPEX EUR/kWh": "Battery CAPEX",
        "Battery fixed OPEX EUR/year": "Battery fixed OPEX",
        "Day-ahead price scale": "Day-ahead prices",
        "Incremental grid connection CAPEX EUR": "Extra connection CAPEX",
        "Battery wear EUR per discharged MWh": "Battery wear",
        "Battery AC round-trip efficiency": "Round-trip efficiency",
        "Export connection MW": "Export limit",
        "PV profile scale": "PV output",
        "Assumed grid curtailment": "Assumed grid curtailment",
    }
    groups = {label: [baseline] for label in labels}
    for row in rows:
        if row["case_type"] == "one_factor":
            groups[row["parameter"]].append(float(row[key]) / 1000)
    ranges = sorted(groups.items(), key=lambda item: max(item[1]) - min(item[1]), reverse=True)

    fig, ax = plt.subplots(figsize=(9.7, 5.5), layout="constrained")
    fig.suptitle("Battery CAPEX has the largest effect in the tested ranges",
                 x=0.09, ha="left", fontsize=17, fontweight="bold", color=NAVY)
    ax.set_title("Annual delta after battery capital recovery  /  € thousands  /  2024–2025 average",
                 loc="left", color=GREY, fontsize=11, pad=12)
    for i, (_, values) in enumerate(ranges):
        lower, upper = min(values), max(values)
        ax.hlines(i, lower, baseline, color=RED, linewidth=9, zorder=3)
        ax.hlines(i, baseline, upper, color=TEAL, linewidth=9, zorder=3)
        ax.scatter([lower, upper], [i, i], s=21, color=NAVY, zorder=5)
    ax.axvline(baseline, color=NAVY, linestyle="--", linewidth=1.2, zorder=4,
               label=f"Base {signed(baseline)}")
    ax.set_yticks(range(len(ranges)), [labels[label] for label, _ in ranges])
    ax.set_xlim(-250, -145)
    ax.invert_yaxis()
    ax.xaxis.set_major_locator(MultipleLocator(10))
    ax.xaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
    style(ax, "x")
    ax.legend(loc="lower right", frameon=False, labelcolor=NAVY)
    fig.savefig(folder / "sensitivity_2024_2025.png", dpi=170, facecolor=BACKGROUND)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    release = parser.parse_args().release
    waterfall(release)
    sensitivity(release)
