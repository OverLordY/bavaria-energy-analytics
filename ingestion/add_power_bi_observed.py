"""Build the observed SMARD page from the same public monthly summary as Streamlit."""

import argparse
import json
from pathlib import Path

from add_power_bi_annual import m_text
from build_power_bi import BG, DARK, MEASURES, NAME, Page, color, key, literal, properties, read, write
from observed_smard import PUBLISHED, SNAPSHOT

ROOT = Path(__file__).resolve().parents[1]
TABLE = "Observed price months"
PAGE_ID = key("observed-2026-vs-2025").hex[:20]
ANNUAL_ID = key("annual-2026-vs-2025").hex[:20]
YEARS = (2025, 2026)
SERIES = {year: f"Observed {year}" for year in YEARS}
BASIS = {"smard_hourly", "mean_of_4_quarters", "mean_of_4_quarters_energy_charts"}
FIELDS = (
    ("month_order", "Month order"), ("month", "Month"), ("expected_hours", "Expected h per year"),
    ("direct_2025", "Direct SMARD h 2025"), ("negative_2025", "Negative h 2025"),
    ("direct_2026", "Direct SMARD h 2026"), ("recovered_2026", "Recovered h 2026"),
    ("verified_2026", "Verified h 2026"), ("negative_2026", "Negative h 2026"),
    ("negative_delta", "Δ negative h"),
)


def add_model(project, rows):
    path = project / f"{NAME}.SemanticModel/model.bim"
    definition = read(path)
    model = definition["model"]
    columns = [
        {"name": label, "sourceColumn": column, "dataType": "string" if column == "month" else "int64",
         "summarizeBy": "none", "lineageTag": str(key(f"{TABLE}/{label}")),
         **({"isHidden": True} if column == "month_order" else {}),
         **({"sortByColumn": "Month order"} if column == "month" else {})}
        for column, label in FIELDS
    ]
    MEASURES[TABLE] = {SERIES[year]: (f"SUM('{TABLE}'[Negative h {year}])", "#,0") for year in YEARS}
    measures = [{"name": name, "expression": expression, "formatString": fmt,
                 "lineageTag": str(key(f"{TABLE}/{name}"))}
                for name, (expression, fmt) in MEASURES[TABLE].items()]
    embedded = m_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    fields = ", ".join(f'"{column}"' for column, _ in FIELDS)
    dtype = ", ".join('{"' + column + '", ' + ("type text" if column == "month" else "Int64.Type") + '}'
                      for column, _ in FIELDS)
    model["tables"] = [row for row in model["tables"] if row["name"] != TABLE] + [{
        "name": TABLE, "lineageTag": str(key(TABLE)), "columns": columns, "measures": measures,
        "partitions": [{"name": TABLE, "mode": "import", "source": {"type": "m", "expression": [
            "let",
            f'    LocalFile = if AnnualComparisonFolder = null or Text.Trim(AnnualComparisonFolder) = "" '
            f'then null else try File.Contents(AnnualComparisonFolder & "\\{SNAPSHOT}") otherwise null,',
            "    Local = if LocalFile = null then null else Json.Document(LocalFile),",
            '    Source = if Local <> null and Local[data_status] = "historical" '
            f'then Local[rows] else Json.Document({embedded}),',
            f"    Rows = Table.FromRecords(Source, {{{fields}}}),",
            f'    Typed = Table.TransformColumnTypes(Rows, {{{dtype}}}, "en-US")',
            "in", "    Typed",
        ]}}],
    }]
    write(path, definition)


def add_page(project, snapshot):
    pages = project / f"{NAME}.Report/definition/pages"
    index = read(pages / "pages.json")
    template = read(pages / ANNUAL_ID / "page.json")
    path = pages / PAGE_ID
    page_name = "2026 vs 2025 · SMARD"
    write(path / "page.json", {
        "$schema": template["$schema"], "name": PAGE_ID, "displayName": page_name,
        "displayOption": "FitToPage", "width": 1360, "height": 960,
        "objects": {"background": [{"properties": {"color": color(BG), "transparency": literal(0)}}]},
    })
    page = Page(path)
    page.header(page_name, "Observed DE–LU day-ahead prices · matched delivery months · Europe/Berlin")
    month = (TABLE, "Month")
    page.visual("comparison", (24, 124, 1312, 220), "clusteredColumnChart", "Hours with a negative day-ahead price",
                {"Category": [month], "Y": [(TABLE, SERIES[year]) for year in YEARS]},
                {"legend": properties(show=True, position="Top", showTitle=False),
                 "categoryAxis": properties(axisType="Categorical", showAxisTitle=False),
                 "valueAxis": properties(showAxisTitle=False)}, (month, "Ascending"))
    chart = path / "visuals" / key(f"{PAGE_ID}/comparison").hex[:20] / "visual.json"
    definition = read(chart)
    definition["visual"]["visualContainerObjects"]["subTitle"] = properties(
        show=True, text="A zero-height bar represents zero negative-price hours.")
    write(chart, definition)
    page.visual("coverage", (24, 354, 1312, 402), "tableEx", "Data coverage and negative-price hours",
                {"Values": [(TABLE, label) for _, label in FIELDS[1:]]},
                {"values": properties(fontSize=11), "columnHeaders": properties(fontSize=12),
                 "grid": properties(rowPadding=2), "total": properties(totals=False)}, (month, "Ascending"))
    page.text("recovery-title", "21 November 2026 · 24 hours recovered", (24, 765, 1312, 54), 23, DARK)
    page.text("recovery-note", snapshot["recovery_note"], (24, 820, 1312, 78), 16, DARK)
    page.text("source", "Sources · Bundesnetzagentur | SMARD.de and Fraunhofer Energy-Charts. "
              "After 1 October 2025, hourly prices are the mean of four quarters.", (24, 906, 1312, 48), 13)
    index["pageOrder"] = [page_id for page_id in index["pageOrder"] if page_id != PAGE_ID]
    index["pageOrder"].insert(index["pageOrder"].index(ANNUAL_ID) + 1, PAGE_ID)
    write(pages / "pages.json", index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--powerbi", type=Path, default=ROOT / "powerbi")
    args = parser.parse_args()
    snapshot = read(PUBLISHED)
    rows = snapshot["rows"]
    columns = {column for column, _ in FIELDS}
    if (snapshot["data_status"] != "historical" or snapshot["bidding_zone"] != "DE–LU"
            or snapshot["time_zone"] != "Europe/Berlin" or snapshot["through"] != "2026-11-30"
            or [row["month_order"] for row in rows] != list(range(1, 12))
            or any(set(row) != columns for row in rows)):
        raise ValueError("Expected the eleven published January–November historical monthly aggregates.")
    add_model(args.powerbi, rows)
    add_page(args.powerbi, snapshot)
    print("Built 2026 vs 2025 · SMARD from the eleven published monthly aggregates.")


if __name__ == "__main__":
    main()
