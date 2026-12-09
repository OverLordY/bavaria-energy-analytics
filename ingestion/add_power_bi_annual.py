"""Add the verified synthetic 2026 comparison to an existing Bavaria PBIP."""

import argparse
from calendar import month_abbr
from decimal import Decimal
from itertools import takewhile
from pathlib import Path
import sys

from build_power_bi import BG, DARK, MEASURES, NAME, Page, color, key, literal, properties, read, write

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "streamlit_app"))
from annual_comparison import HOUR_COUNTS, MANIFEST, YEARS, load_annual

METRICS = "Annual comparison"
MONTHLY = "Annual negative price months"
PAGE = "2026 vs 2025"
PAGE_ID = key("annual-2026-vs-2025").hex[:20]
NUMBER_FORMAT = "#,0.##"
MONTH_LABELS = list(month_abbr)[1:]
SOURCE = ROOT / "data/demo/annual/2026-vs-2025"


def annual_rows(source):
    manifest = read(source / MANIFEST)
    if manifest["data_status"] != "synthetic" or manifest.get("release_scope", "full") != "full":
        raise ValueError("Use the full synthetic release for this Power BI page.")
    findings, months = load_annual(source, manifest)
    after_header = findings.split("| Metric | 2025 | 2026 |\n| --- | ---: | ---: |\n", 1)[1]
    comparison = []
    for index, row in enumerate(takewhile(lambda line: line.startswith("|"), after_header.splitlines()), start=1):
        metric, first, second = (part.strip() for part in row.strip("|").split("|"))
        comparison.append((index, metric, Decimal(first.replace(",", "")), Decimal(second.replace(",", ""))))
    if not comparison or len({row[1] for row in comparison}) != len(comparison):
        raise ValueError("Expected distinct numeric rows in the annual findings table.")
    monthly = []
    for row in months.itertuples(index=False):
        year, month = row.market_month.split("-")
        number = int(month)
        monthly.append((number, MONTH_LABELS[number - 1], year, int(row.negative_hours), int(row.priced_intervals)))
    hours = {year: sum(row[3] for row in monthly if row[2] == year) for year in YEARS}
    negative = next(row for row in comparison if row[1] == "Negative-price hours, hourly series")
    if len(monthly) != 24 or tuple(hours.values()) != negative[2:]:
        raise ValueError("The monthly chart does not match the annual negative-price totals.")
    curtailment = next((line.split(". SMARD coverage", 1)[0].replace("**", "") + "."
                        for line in findings.splitlines() if line.startswith("Matched Bavarian PV curtailment")), "")
    return comparison, monthly, curtailment


def m_value(value):
    if isinstance(value, str):
        escaped = value.replace("#", "#(0023)").replace('"', '""')
        return f'"{escaped}"'
    return str(value)


def table(name, rows, fields, sort=None):
    dtype = {"string": "type text", "double": "type number", "int64": "Int64.Type"}
    columns = [
        {"name": label, "sourceColumn": column, "dataType": kind, "summarizeBy": "none",
         "lineageTag": str(key(f"{name}/{label}")), **({"formatString": NUMBER_FORMAT} if kind == "double" else {}),
         **({"isHidden": True} if label.endswith("order") or label.endswith("input") else {})}
        for column, label, kind in fields
    ]
    if sort:
        next(column for column in columns if column["name"] == sort[0])["sortByColumn"] = sort[1]
    fields_m = ", ".join(m_value(field) for field, _, _ in fields)
    rows_m = ["        {" + ", ".join(map(m_value, row)) + "}" for row in rows]
    convert = ", ".join(f'{{"{column}", {dtype[kind]}}}' for column, _, kind in fields)
    return {
        "name": name, "lineageTag": str(key(name)), "columns": columns,
        "partitions": [{"name": name, "mode": "import", "source": {"type": "m", "expression": [
            "let",
            f"    Source = #table({{{fields_m}}}, {{",
            *(row + "," for row in rows_m[:-1]),
            rows_m[-1],
            "    }),",
            f'    Typed = Table.TransformColumnTypes(Source, {{{convert}}}, "en-US")',
            "in", "    Typed",
        ]}}],
    }


def add_model(project, comparison, months):
    path = project / f"{NAME}.SemanticModel/model.bim"
    definition = read(path)
    model = definition["model"]
    metrics = table(METRICS, comparison, (
        ("metric_order", "Metric order", "int64"), ("metric", "Metric", "string"),
        ("value_2025", "2025", "double"), ("value_2026", "2026", "double"),
    ), ("Metric", "Metric order"))
    monthly = table(MONTHLY, months, (
        ("month_order", "Month order", "int64"), ("month", "Month", "string"), ("year", "Delivery year", "string"),
        ("negative_hours", "Negative hours input", "int64"), ("priced_hours", "Priced hours input", "int64"),
    ), ("Month", "Month order"))
    monthly["measures"] = [{"name": name, "expression": expression, "formatString": fmt,
                            "lineageTag": str(key(f"{MONTHLY}/{name}"))}
                           for name, (expression, fmt) in MEASURES[MONTHLY].items()]
    model["tables"] = [row for row in model["tables"] if row["name"] not in (METRICS, MONTHLY)] + [metrics, monthly]
    write(path, definition)


def add_page(project, comparison, curtailment):
    pages = project / f"{NAME}.Report/definition/pages"
    index = read(pages / "pages.json")
    template = read(pages / index["pageOrder"][0] / "page.json")
    path = pages / PAGE_ID
    write(path / "page.json", {
        "$schema": template["$schema"], "name": PAGE_ID, "displayName": PAGE,
        "displayOption": "FitToPage", "width": 1360, "height": 960,
        "objects": {"background": [{"properties": {"color": color(BG), "transparency": literal(0)}}]},
    })
    page = Page(path, synthetic=True)
    hours = HOUR_COUNTS[YEARS[0]]
    page.header(PAGE, f"Synthetic demonstration · Germany–Luxembourg day-ahead prices · {hours:,} hourly prices per year")
    figures = {metric: (first, second) for _, metric, first, second in comparison}
    old, new = figures["Negative-price hours, hourly series"]
    old_price, new_price = figures["Mean day-ahead price, €/MWh"]
    page.text("annual-change",
              f"Negative-price time changed from {old:,.0f} to {new:,.0f} hours ({new - old:+,.0f} h). "
              f"Mean day-ahead price moved from €{old_price:,.2f} to €{new_price:,.2f}/MWh.",
              (24, 116, 1312, 44), 17, DARK)
    month = (MONTHLY, "Month")
    page.visual("negative-prices", (24, 166, 1312, 267), "clusteredColumnChart", "Monthly negative-price hours",
                {"Category": [month], "Series": [(MONTHLY, "Delivery year")],
                 "Y": [(MONTHLY, "Negative-price hours")], "Tooltips": [(MONTHLY, "Priced delivery hours")]},
                {"legend": properties(show=True, position="Top", showTitle=False),
                 "categoryAxis": properties(axisType="Categorical", showAxisTitle=False),
                 "valueAxis": properties(showAxisTitle=False)}, (month, "Ascending"))
    chart = path / "visuals" / key(f"{PAGE_ID}/negative-prices").hex[:20] / "visual.json"
    definition = read(chart)
    definition["visual"]["visualContainerObjects"]["subTitle"] = properties(show=False)
    write(chart, definition)
    page.visual("results", (24, 448, 1312, 442), "tableEx", "Annual results in matching delivery windows",
                {"Values": [(METRICS, column) for column in ("Metric", *YEARS)]},
                {"grid": properties(rowPadding=2), "values": properties(fontSize=11),
                 "columnHeaders": properties(fontSize=12)}, ((METRICS, "Metric"), "Ascending"))
    page.text("notes", "Hourly series · Europe/Berlin. Forchheim irradiance is local. Battery and procurement outcomes are scenarios.",
              (24, 900, 628, 55), 13)
    if curtailment:
        page.text("curtailment", curtailment, (666, 900, 670, 55), 13)
    index["pageOrder"] = [page_id for page_id in index["pageOrder"] if page_id != PAGE_ID]
    index["pageOrder"].insert(1, PAGE_ID)
    write(pages / "pages.json", index)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annual-root", type=Path, default=SOURCE, help="Verified full synthetic Streamlit release")
    parser.add_argument("--powerbi", type=Path, default=ROOT / "powerbi")
    args = parser.parse_args()
    MEASURES[MONTHLY] = {
        "Negative-price hours": (f"SUM('{MONTHLY}'[Negative hours input])", "#,0"),
        "Priced delivery hours": (f"SUM('{MONTHLY}'[Priced hours input])", "#,0"),
    }
    comparison, months, curtailment = annual_rows(args.annual_root)
    add_model(args.powerbi, comparison, months)
    add_page(args.powerbi, comparison, curtailment)
    print(f"Added {PAGE} with {len(comparison)} annual metrics and 24 month-year values.")
