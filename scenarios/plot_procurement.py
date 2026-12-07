"""Plot the trade-off between average procurement cost and expensive days."""

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.ticker import FormatStrFormatter, MultipleLocator

LABELS = {
    "spot": ("Spot", "#51677b", (-13, 14), "right"),
    "ppa": ("Fixed-block PPA", "#196aad", (-13, 8), "right"),
    "spot_flex": ("Spot + flexible demand", "#007f72", (13, -19), "left"),
}


def plot(release):
    with (release / "period_comparison.csv").open(newline="", encoding="utf-8") as file:
        rows = [r for r in csv.DictReader(file) if r["period_role"] == "evaluation_combined"]

    background, ink = "#f8fbfc", "#193446"
    fig, ax = plt.subplots(figsize=(9.0, 5.2), layout="constrained")
    fig.suptitle("Average procurement cost and expensive-day exposure", x=0.105, ha="left",
                 fontsize=17, fontweight="bold", color=ink)
    ax.set_title("2024–2025  /  Same synthetic plant and day-ahead price series", loc="left",
                 fontsize=11, color="#51677b", pad=12)
    ax.set_facecolor(background)
    ax.set_xlabel("Weighted cost, €/MWh", color=ink)
    ax.set_ylabel("95th percentile of daily cost, € thousands", color=ink)
    ax.xaxis.set_major_formatter(FormatStrFormatter("%.1f"))
    ax.yaxis.set_major_locator(MultipleLocator(0.5))
    ax.yaxis.set_major_formatter(FormatStrFormatter("%.1f"))
    ax.grid(color="#dde7ec")
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.tick_params(length=0, pad=6, labelcolor="#51677b")
    for row in rows:
        label, color, offset, align = LABELS[row["scenario"]]
        x = float(row["comparison_eur_mwh"])
        y = float(row["p95_daily_comparison_eur"]) / 1000
        ax.scatter(x, y, s=106, color=color, zorder=3)
        ax.annotate(f"{label}\n{x:.2f} €/MWh  ·  €{y:.2f}k/day", (x, y), xytext=offset,
                    textcoords="offset points", ha=align, va="center", color=color, fontsize=11)
    ax.margins(x=0.41, y=0.31)
    fig.savefig(release / "cost_risk_2024_2025.png", dpi=170, facecolor=background)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    plot(parser.parse_args().release)
