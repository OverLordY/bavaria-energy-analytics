"""Connect the local Power BI annual page to the verified Streamlit release."""

import argparse
from calendar import month_abbr
from decimal import Decimal, InvalidOperation
from itertools import takewhile
import json
from pathlib import Path
import sys
import tempfile

from build_power_bi import BG, DARK, MEASURES, NAME, Page, color, key, literal, properties, read, write

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "streamlit_app"))
from annual_comparison import FINDINGS, MARKET, THROUGH, YEARS, select_annual

DATA_FOLDER = ROOT / "data/local/powerbi-annual/2026-vs-2025"
DEMO_SOURCE = ROOT / "data/demo/annual/2026-vs-2025"
SNAPSHOT = "annual_release.json"
TABLE = "Annual release"
PARAMETER = "AnnualComparisonFolder"
PAGE = "2026 vs 2025"
PAGE_ID = key("annual-2026-vs-2025").hex[:20]
PRICE = "Mean day-ahead price, €/MWh"
NEGATIVE_HOURS = "Negative-price hours, hourly series"
MONTHS = list(month_abbr)[1:]

FIELDS = (
    ("row_type", "Row type", "string"),
    ("metric_order", "Metric order", "int64"),
    ("metric", "Metric", "string"),
    ("value_2025", "2025 input", "double"),
    ("value_2026", "2026 input", "double"),
    ("month_order", "Month order", "int64"),
    ("month", "Month", "string"),
    ("year", "Delivery year", "string"),
    ("negative_hours", "Negative hours input", "int64"),
    ("priced_hours", "Priced hours input", "int64"),
    ("release_label", "Release label input", "string"),
    ("findings", "Findings input", "string"),
    ("coverage_note", "Coverage input", "string"),
)

MONTH_FILTERS = f"REMOVEFILTERS('{TABLE}'[Month], '{TABLE}'[Month order], '{TABLE}'[Delivery year])"
METRIC_FILTERS = f"REMOVEFILTERS('{TABLE}'[Metric], '{TABLE}'[Metric order])"
DAX_MEASURES = {
    **{year: (f"CALCULATE(IF(HASONEVALUE('{TABLE}'[Metric]), MAX('{TABLE}'[{year} input])), {MONTH_FILTERS})",
              "#,0.##") for year in YEARS},
    "Negative-price hours": (f"CALCULATE(SUM('{TABLE}'[Negative hours input]), {METRIC_FILTERS})", "#,0"),
    "Priced delivery hours": (f"CALCULATE(SUM('{TABLE}'[Priced hours input]), {METRIC_FILTERS})", "#,0"),
    **{label: (f"""CALCULATE(SELECTEDVALUE('{TABLE}'[{column}]), REMOVEFILTERS('{TABLE}'), '{TABLE}'[Row type] = "release")""", "")
       for label, column in (("Release", "Release label input"), ("Findings", "Findings input"),
                             ("Coverage", "Coverage input"))},
}


def annual_metrics(findings, scope):
    findings = findings.replace("\r\n", "\n")
    header = "| Metric | 2025 | 2026 |\n| --- | ---: | ---: |\n"
    if header not in findings:
        raise ValueError("The annual findings table is missing.")
    metrics = {}
    for line in takewhile(lambda row: row.startswith("|"), findings.split(header, 1)[1].splitlines()):
        name, first, second = (part.strip() for part in line.strip("|").split("|"))
        if name in metrics:
            raise ValueError(f"Duplicate annual finding: {name}")
        try:
            metrics[name] = tuple(Decimal(value.replace(",", "")) for value in (first, second))
        except InvalidOperation as error:
            raise ValueError(f"Invalid annual value: {name}") from error
    if (len(metrics) != (16 if scope == "full" else 5) or not {PRICE, NEGATIVE_HOURS} <= metrics.keys()
            or any(not value.is_finite() for pair in metrics.values() for value in pair)):
        raise ValueError("The annual findings do not match the release scope.")
    return metrics


def snapshot_payload(selected):
    _, manifest, findings, months = selected
    version = manifest["release"]
    status = manifest["data_status"]
    scope = manifest.get("release_scope", "full")
    metrics = annual_metrics(findings, scope)
    monthly = []
    for row in months.itertuples(index=False):
        year, month = row.market_month.split("-")
        number = int(month)
        monthly.append({"row_type": "month", "month_order": number, "month": MONTHS[number - 1], "year": year,
                        "negative_hours": int(row.negative_hours), "priced_hours": int(row.priced_intervals)})
    counts = tuple(sum(row["negative_hours"] for row in monthly if row["year"] == year) for year in YEARS)
    if (len(monthly) != 24 or counts != metrics[NEGATIVE_HOURS]
            or any(not 0 <= row["negative_hours"] <= row["priced_hours"] for row in monthly)):
        raise ValueError("The annual negative-price finding does not match the monthly chart.")

    old, new = counts
    old_price, new_price = metrics[PRICE]
    if status == "synthetic":
        label = "Synthetic demonstration"
    else:
        label = "Historical release"
    if scope == "quarterly_baseline":
        label += " · market and weather · financial scenarios pending"
    grid = next((line.split(" [", 1)[0].replace("**", "")
                 for line in findings.splitlines() if line.startswith("Matched Bavarian PV curtailment")), "")
    summary = (
        f"Negative-price hours moved from {old:,} to {new:,} ({new - old:+,} h). "
        f"Mean day-ahead price moved from €{old_price:,.2f} to €{new_price:,.2f}/MWh."
    )
    coverage = "Full calendar years · Europe/Berlin · Forchheim irradiance is local."
    if grid:
        coverage = grid
    return {
        "release": version,
        "data_status": status,
        "release_scope": scope,
        "delivery_through": THROUGH,
        "streamlit_source_sha256": {name: manifest["sha256"][name]
                                    for name in (FINDINGS, MARKET, f"bi/{version}/bi_manifest.json")},
        "rows": [
            {"row_type": "release", "release_label": f"{label} · release {version}",
             "findings": summary, "coverage_note": coverage},
            *({"row_type": "metric", "metric_order": number, "metric": metric,
               "value_2025": float(pair[0]), "value_2026": float(pair[1])}
              for number, (metric, pair) in enumerate(metrics.items(), start=1)),
            *monthly,
        ],
    }



def export_snapshot(selected, output):
    payload = snapshot_payload(selected)
    output.mkdir(parents=True, exist_ok=True)
    file = output / SNAPSHOT
    content = (json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    if file.exists() and file.read_bytes() == content:
        return payload, False
    # Power BI imports labels, metrics and chart points in a single read.
    with tempfile.NamedTemporaryFile(dir=output, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(content)
    try:
        temporary.replace(file)
    finally:
        temporary.unlink(missing_ok=True)
    return payload, True


def m_text(text):
    escaped = text.replace("#", "#(0023)").replace('"', '""')
    return f'"{escaped}"'


def add_model(project, demo):
    path = project / f"{NAME}.SemanticModel/model.bim"
    definition = read(path)
    model = definition["model"]
    parameter = {
        "name": PARAMETER, "kind": "m",
        "expression": 'null meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=false]',
        "annotations": [{"name": "PBI_ResultType", "value": "Text"}],
    }
    model["expressions"] = [row for row in model.get("expressions", []) if row["name"] != PARAMETER] + [parameter]
    old = {"Annual comparison", "Annual negative price months", TABLE}
    for annotation in model.get("annotations", []):
        if annotation["name"] == "PBI_QueryOrder":
            entries = json.loads(annotation["value"])
            annotation["value"] = json.dumps([name for name in entries if name not in old | {PARAMETER}]
                                              + [PARAMETER, TABLE])
    orders = {"Metric": "Metric order", "Month": "Month order"}
    shown = {"Metric", "Month", "Delivery year"}
    columns = [
        {"name": label, "sourceColumn": column, "dataType": kind, "summarizeBy": "none",
         "lineageTag": str(key(f"{TABLE}/{label}")), **({"isHidden": True} if label not in shown else {}),
         **({"sortByColumn": orders[label]} if label in orders else {})}
        for column, label, kind in FIELDS
    ]
    dtype = {"string": "type text", "double": "type number", "int64": "Int64.Type"}
    fields = ", ".join(f'"{column}"' for column, _, _ in FIELDS)
    convert = ", ".join(f'{{"{column}", {dtype[kind]}}}' for column, _, kind in FIELDS)
    measures = [{"name": name, "expression": expression, "lineageTag": str(key(f"{TABLE}/{name}")),
                 **({"formatString": fmt} if fmt else {})}
                for name, (expression, fmt) in DAX_MEASURES.items()]
    embedded = m_text(json.dumps(demo, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    model["tables"] = [row for row in model["tables"] if row["name"] not in old] + [{
        "name": TABLE, "lineageTag": str(key(TABLE)), "columns": columns, "measures": measures,
        "partitions": [{"name": TABLE, "mode": "import", "source": {"type": "m", "expression": [
            "let",
            f"    Source = if {PARAMETER} = null or {PARAMETER} = {m_text('')} then Json.Document({embedded})",
            f'             else Json.Document(File.Contents({PARAMETER} & "\\{SNAPSHOT}")),',
            f"    Rows = Table.FromRecords(Source[rows], {{{fields}}}, MissingField.UseNull),",
            f'    Typed = Table.TransformColumnTypes(Rows, {{{convert}}}, "en-US")',
            "in", "    Typed",
        ]}}],
    }]
    write(path, definition)


def add_page(project):
    pages = project / f"{NAME}.Report/definition/pages"
    index = read(pages / "pages.json")
    template = read(pages / index["pageOrder"][0] / "page.json")
    path = pages / PAGE_ID
    write(path / "page.json", {
        "$schema": template["$schema"], "name": PAGE_ID, "displayName": PAGE,
        "displayOption": "FitToPage", "width": 1360, "height": 960,
        "objects": {"background": [{"properties": {"color": color(BG), "transparency": literal(0)}}]},
    })
    MEASURES[TABLE] = DAX_MEASURES
    page = Page(path)
    page.header(PAGE, "Germany–Luxembourg day-ahead prices · 8,760 hourly prices per year")
    for field, rect in (("Release", (24, 107, 1312, 54)), ("Findings", (24, 166, 1312, 54)),
                        ("Coverage", (24, 891, 1312, 59))):
        page.visual(field.lower(), rect, "card", roles={"Values": [(TABLE, field)]},
                    objects={"labels": properties(fontSize=13), "categoryLabels": properties(show=False)})
    month = (TABLE, "Month")
    page.visual("negative-prices", (24, 231, 1312, 236), "clusteredColumnChart", "Monthly negative-price hours",
                {"Category": [month], "Series": [(TABLE, "Delivery year")],
                 "Y": [(TABLE, "Negative-price hours")], "Tooltips": [(TABLE, "Priced delivery hours")]},
                {"legend": properties(show=True, position="Top", showTitle=False),
                 "categoryAxis": properties(axisType="Categorical", showAxisTitle=False),
                 "valueAxis": properties(showAxisTitle=False)}, (month, "Ascending"))
    chart = path / "visuals" / key(f"{PAGE_ID}/negative-prices").hex[:20] / "visual.json"
    definition = read(chart)
    definition["visual"]["visualContainerObjects"]["subTitle"] = properties(
        show=True, text="A zero-height bar represents 0 negative-price hours. The release verifies every delivery hour.")
    write(chart, definition)
    page.visual("results", (24, 476, 1312, 403), "tableEx", "Annual results in matching delivery windows",
                {"Values": [(TABLE, column) for column in ("Metric", *YEARS)]},
                {"grid": properties(rowPadding=2), "values": properties(fontSize=11),
                 "columnHeaders": properties(fontSize=12),
                 "total": properties(totals=False)}, ((TABLE, "Metric"), "Ascending"))
    for token in ("annual-change", "notes", "curtailment"):
        obsolete = path / "visuals" / key(f"{PAGE_ID}/{token}").hex[:20]
        if (obsolete / "visual.json").is_file() and len(list(obsolete.iterdir())) == 1:
            (obsolete / "visual.json").unlink()
            obsolete.rmdir()
    index["pageOrder"] = [page_id for page_id in index["pageOrder"] if page_id != PAGE_ID]
    index["pageOrder"].insert(1, PAGE_ID)
    write(pages / "pages.json", index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annual-root", type=Path, default=DEMO_SOURCE, help="Verified full synthetic Streamlit release")
    parser.add_argument("--powerbi", type=Path, default=ROOT / "powerbi")
    args = parser.parse_args()
    selected, errors = select_annual(None, annual_root=args.annual_root, data_status="synthetic")
    if selected is None:
        parser.exit(1, f"No verified annual release. {errors[0] if errors else ''}\n")
    if selected[1].get("release_scope", "full") != "full":
        parser.exit(1, "The public report requires the full synthetic annual release.\n")
    snapshot = snapshot_payload(selected)
    add_model(args.powerbi, snapshot)
    add_page(args.powerbi)
    print(f"Built {PAGE} with the synthetic fallback from release {snapshot['release']}.")


if __name__ == "__main__":
    main()
