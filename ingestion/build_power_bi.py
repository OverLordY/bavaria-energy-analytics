"""Add the Bavaria pages, model, and map to a Microsoft Power BI authoring CLI scaffold."""

import argparse
import json
from pathlib import Path
import shutil
import uuid

SCHEMA = "https://developer.microsoft.com/json-schemas/fabric"
NAME = "Bavaria"
DARK, TEXT, MUTED, BG, BORDER = "#12312C", "#12312C", "#47635C", "#F0F5F2", "#DBE7E1"
SOLAR, BATTERY, SKY = "#BC6416", "#167369", "#35648A"
W, H = 1360, 960
MONTH = ("Months", "Month")
MONTH_AXIS = ("Months", "Month key")
YEAR = ("Months", "Year")
DIST = ("Districts", "District")
AGS = ("Districts", "Kreis AGS")
REGION = ("Districts", "Administrative region")
MARKET = "Market hourly"
NATIVE = "Market native 15m"
STOCK = "Installed capacity"
ADDS = "Capacity additions"
TSO = "Netztransparenz"
STATE = "SMARD Bavaria"
NATIONAL = "SMARD Germany"
BATTERY_SCENARIO = "Battery economics"
PROCUREMENT = "Procurement"
RELEASE = "2026-12-02"
MAP_FILE = "BavariaDistricts.topojson"


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def key(name):
    return uuid.uuid5(uuid.NAMESPACE_URL, f"bavaria-solar-storage/{name}")


MONTH_COL = ("market_month", "Month key", "dateTime")
MARKET_FIELDS = [
    MONTH_COL, ("expected_hours", "Expected hours input", "double"),
    ("priced_hours", "Priced hours input", "double"), ("negative_hours", "Negative hours input", "double"),
    ("price_time_integral", "Price time integral", "double"), ("pv_revenue_proxy_eur", "PV revenue input", "double"),
    ("priced_pv_mwh", "Priced PV input", "double"),
]
AGS_COL = ("kreis_ags", "Kreis AGS", "string")
DATE_COL = ("month_start", "Month key", "dateTime")
CAPACITY_COLS = [
    ("pv_gross_mwp", "PV MWp input", "double"), ("battery_net_mw", "Battery MW input", "double"),
    ("battery_usable_mwh", "Battery MWh input", "double"),
]
SOURCES = {
    "Months": ("months", [DATE_COL, ("year", "Year", "int64"), ("year_month", "Month", "string")]),
    "Districts": ("districts", [AGS_COL, ("district_label", "District", "string"),
        ("kreis_type", "District type", "string"), ("regierungsbezirk_name", "Administrative region", "string")]),
    MARKET: ("market_hourly", MARKET_FIELDS),
    NATIVE: ("market_native_15m", MARKET_FIELDS),
    STOCK: ("installed_capacity", [AGS_COL, *CAPACITY_COLS, ("pv_units", "PV unit count input", "int64"),
        ("battery_units", "Battery unit count input", "int64")]),
    ADDS: ("capacity_additions", [AGS_COL, ("data_year", "Year sort", "int64"), ("period", "Period", "string"),
        *CAPACITY_COLS]),
    TSO: ("tso_coverage", [DATE_COL, ("calendar_window", "Window", "string"), ("source_status", "Source status", "string"),
        ("requested_days", "Requested days input", "int64"), ("days_with_starts", "Days with starts input", "int64"),
        ("published_rows", "Published rows input", "int64")]),
    STATE: ("bavaria_pv_redispatch", [DATE_COL, ("pv_reduction_gwh", "PV reductions GWh input", "double")]),
    BATTERY_SCENARIO: (f"bankability/{RELEASE}/annual_comparison", [
        ("market_year", "Year", "int64"), ("year_role", "Year role", "string"),
        ("pv_only_operating_eur", "PV operating input", "double"),
        ("hybrid_operating_eur", "Hybrid operating input", "double"),
        ("delta_operating_eur", "Operating uplift input", "double"),
        ("delta_after_capital_recovery_eur", "After capital input", "double"),
    ]),
    PROCUREMENT: (f"procurement/{RELEASE}/period_comparison", [
        ("period_id", "Period", "string"), ("scenario", "Strategy", "string"),
        ("comparison_cost_eur", "Cost input", "double"),
        ("delta_to_spot_eur", "Delta input", "double"),
        ("demand_mwh", "Demand input", "double"),
        ("p95_daily_comparison_eur", "P95 input", "double"),
        ("ppa_mwh", "Block input", "double"),
        ("peak_import_mw", "Peak input", "double"),
        ("shifted_mwh", "Shifted MWh input", "double"),
    ]),
    NATIONAL: ("germany_renewable_redispatch", [DATE_COL, ("breakdown", "Breakdown", "string"),
        ("category", "Network type", "string"), ("published_gwh", "Published GWh input", "double")]),
}
FORMAT_VALUE = "#,0.00"
FORMAT_INTEGER = "#,0"
FORMAT_PERCENT = "0.00%"


def quantified(table, input_name):
    return f"SUM('{table}'[{input_name}])"


def negative_rate():
    return f"DIVIDE({quantified(MARKET, 'Negative hours input')}, {quantified(MARKET, 'Priced hours input')})"


def weighted(table, x, y):
    return f"DIVIDE({quantified(table, x)}, {quantified(table, y)})"


def grid_breakdown(category):
    return (f'CALCULATE({quantified(NATIONAL, "Published GWh input")}, '
            f"'{NATIONAL}'[Breakdown] = \"causing_network_level\", '{NATIONAL}'[Network type] = \"{category}\")")


def battery_average(field):
    return f"AVERAGE('{BATTERY_SCENARIO}'[{field}])"


def period_value(expression):
    scope = f"HASONEVALUE('{PROCUREMENT}'[Period]) && HASONEVALUE('{PROCUREMENT}'[Strategy])"
    return f"IF({scope}, {expression})"


def procurement_evaluation(measure):
    return f'CALCULATE([{measure}], FILTER(ALL(\'{PROCUREMENT}\'[Period]), \'{PROCUREMENT}\'[Period] = "2024–2025"))'


MEASURES = {
    MARKET: {
        "Hourly negative price hours": (quantified(MARKET, "Negative hours input"), FORMAT_VALUE),
        "Hourly negative time share": (negative_rate(), FORMAT_PERCENT),
        "Hourly average price": (weighted(MARKET, "Price time integral", "Priced hours input"), FORMAT_VALUE),
        "Hourly PV capture price": (weighted(MARKET, "PV revenue input", "Priced PV input"), FORMAT_VALUE),
        "Priced hours": (quantified(MARKET, "Priced hours input"), FORMAT_VALUE),
    },
    NATIVE: {
        "Native 15m negative price hours": (quantified(NATIVE, "Negative hours input"), FORMAT_VALUE),
        "Native 15m PV capture price": (weighted(NATIVE, "PV revenue input", "Priced PV input"), FORMAT_VALUE),
    },
    STOCK: {
        "PV gross MWp": (quantified(STOCK, "PV MWp input"), FORMAT_VALUE),
        "Battery net MW": (quantified(STOCK, "Battery MW input"), FORMAT_VALUE),
        "Battery usable MWh": (quantified(STOCK, "Battery MWh input"), FORMAT_VALUE),
        "Districts shown": ("DISTINCTCOUNT('Installed capacity'[Kreis AGS])", FORMAT_INTEGER),
    },
    ADDS: {
        "New PV gross MWp": (quantified(ADDS, "PV MWp input"), FORMAT_VALUE),
        "New battery net MW": (quantified(ADDS, "Battery MW input"), FORMAT_VALUE),
        "New battery usable MWh": (quantified(ADDS, "Battery MWh input"), FORMAT_VALUE),
    },
    TSO: {
        "Published TSO rows": (quantified(TSO, "Published rows input"), FORMAT_INTEGER),
        "Days with published starts": (quantified(TSO, "Days with starts input"), FORMAT_INTEGER),
        "Days requested": (quantified(TSO, "Requested days input"), FORMAT_INTEGER),
    },
    STATE: {
        "Bavaria PV reductions GWh": (quantified(STATE, "PV reductions GWh input"), FORMAT_VALUE),
        "Official Bavaria months": ("COUNT('SMARD Bavaria'[PV reductions GWh input])", FORMAT_INTEGER),
    },
    BATTERY_SCENARIO: {
        "PV operating cash": (battery_average("PV operating input"), FORMAT_VALUE),
        "Hybrid operating cash": (battery_average("Hybrid operating input"), FORMAT_VALUE),
        "Battery operating uplift": (battery_average("Operating uplift input"), FORMAT_VALUE),
        "Battery after capital recovery": (battery_average("After capital input"), FORMAT_VALUE),
    },
    PROCUREMENT: {
        "Total procurement cost": (period_value(quantified(PROCUREMENT, "Cost input")), FORMAT_VALUE),
        "Cost vs spot": (period_value(quantified(PROCUREMENT, "Delta input")), FORMAT_VALUE),
        "Weighted procurement price": (period_value(weighted(PROCUREMENT, "Cost input", "Demand input")), FORMAT_VALUE),
        "P95 daily cost": (period_value(
            f"MAX('{PROCUREMENT}'[P95 input])"), FORMAT_VALUE),
        "Hedged energy share": (period_value(weighted(PROCUREMENT, "Block input", "Demand input")), FORMAT_PERCENT),
        "Peak import": (period_value(f"MAX('{PROCUREMENT}'[Peak input])"), FORMAT_VALUE),
        "Shifted energy": (period_value(quantified(PROCUREMENT, "Shifted MWh input")), FORMAT_VALUE),
        "Evaluation unit price": (procurement_evaluation("Weighted procurement price"), FORMAT_VALUE),
        "Evaluation P95": (procurement_evaluation("P95 daily cost"), FORMAT_VALUE),
    },
    NATIONAL: {
        "Transmission-caused GWh": (grid_breakdown("transmission"), FORMAT_VALUE),
        "Distribution-caused GWh": (grid_breakdown("distribution"), FORMAT_VALUE),
    },
}


def model_definition(model_dir, data_root):
    types = {"dateTime": "type date", "int64": "Int64.Type", "double": "type number", "string": "type text"}
    tables = []
    for name, (stem, columns) in SOURCES.items():
        fields = []
        for source, label, dtype in columns:
            field = {"name": label, "sourceColumn": source, "dataType": dtype, "summarizeBy": "none",
                     "lineageTag": str(key(f"{name}/{label}")),
                     "isHidden": name not in ("Months", "Districts") and label not in ("Period", "Year", "Year role", "Strategy")}
            if dtype == "dateTime":
                field["formatString"] = "yyyy-MM-dd"
                field["annotations"] = [{"name": "UnderlyingDateTimeDataType", "value": "Date"}]
            if name == ADDS and label == "Period":
                field["sortByColumn"] = "Year sort"
            fields.append(field)
        convert = ", ".join(f'{{"{source}", {types[dtype]}}}' for source, _, dtype in columns)
        separator = chr(92)
        file_name = stem.replace("/", separator)
        root = "DataFolder"
        if "/" in stem:
            root = (f'Text.BeforeDelimiter(Text.TrimEnd(Text.Replace(DataFolder, "/", "{separator}"), '
                    f'"{separator}"), "{separator}", {{1, RelativePosition.FromEnd}})')
        file_expression = f'{root} & "{separator}{file_name}.csv"'
        display_steps = []
        output_step = "Typed"
        if name == PROCUREMENT:
            display_steps = [
                '    Friendly = Table.TransformColumns(Typed, {{"scenario", each '
                'if _ = "spot" then "Spot" else if _ = "ppa" then "PPA + spot" '
                'else if _ = "spot_flex" then "Spot + flexibility" else _, type text}})',
            ]
            output_step = "Friendly"
        expression = [
            "let",
            f'    Source = Csv.Document(File.Contents({file_expression}), [Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),',
            "    Headers = Table.PromoteHeaders(Source, [PromoteAllScalars=true]),",
            f'    Typed = Table.TransformColumnTypes(Headers, {{{convert}}}, "en-US")' + ("," if display_steps else ""),
            *display_steps,
            f"in {output_step}",
        ]
        measures = [{"name": measure, "expression": formula, "formatString": fmt,
                     "lineageTag": str(key(f"{name}/{measure}"))}
                    for measure, (formula, fmt) in MEASURES.get(name, {}).items()]
        tables.append({"name": name, "lineageTag": str(key(name)), "columns": fields, "measures": measures,
                       "partitions": [{"name": name, "mode": "import", "source": {"type": "m", "expression": expression}}],
                       "annotations": [{"name": "PBI_ResultType", "value": "Table"}]})
    links = [(table, "Month key", "Months", "Month key") for table in (MARKET, NATIVE, TSO, STATE, NATIONAL)]
    links += [(table, "Kreis AGS", "Districts", "Kreis AGS") for table in (STOCK, ADDS)]
    relations = [{"name": str(key(f"{a}/{c}")), "fromTable": a, "fromColumn": b,
                  "toTable": c, "toColumn": d, "crossFilteringBehavior": "oneDirection"}
                 for a, b, c, d in links]
    folder = str(data_root).replace('"', '""')
    parameter = {"name": "DataFolder", "kind": "m",
                 "expression": f'"{folder}" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]',
                 "annotations": [{"name": "PBI_ResultType", "value": "Text"}]}
    write(model_dir / "model.bim", {"name": NAME, "compatibilityLevel": 1600, "model": {
        "culture": "en-GB", "sourceQueryCulture": "en-US", "defaultPowerBIDataSourceVersion": "powerBI_V3",
        "tables": tables, "relationships": relations, "expressions": [parameter], "annotations": [
            {"name": "PBI_QueryOrder", "value": json.dumps(["DataFolder", *SOURCES])},
            {"name": "__PBI_TimeIntelligenceEnabled", "value": "0"},
        ],
    }})
    write(model_dir / "definition.pbism", {
        "$schema": f"{SCHEMA}/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.0", "settings": {"qnaEnabled": False},
    })
    write(model_dir / ".platform", {
        "$schema": f"{SCHEMA}/gitIntegration/platformProperties/2.0.0/schema.json",
        "metadata": {"type": "SemanticModel", "displayName": NAME},
        "config": {"version": "2.0", "logicalId": str(key("semantic-model"))},
    })


def literal(value):
    if isinstance(value, bool):
        token = str(value).lower()
    elif isinstance(value, str):
        token = "'" + value.replace("'", "''") + "'"
    else:
        token = f"{value}D"
    return {"expr": {"Literal": {"Value": token}}}


def color(value):
    return {"solid": {"color": literal(value)}}


def properties(**values):
    return [{"properties": {k: literal(v) for k, v in values.items()}}]


def project(field):
    table, name = field
    kind = "Measure" if name in MEASURES.get(table, {}) else "Column"
    return {"field": {kind: {"Expression": {"SourceRef": {"Entity": table}}, "Property": name}},
            "queryRef": f"{table}.{name}", "nativeQueryRef": name}


def frame(title, transparent=False):
    items = {
        "background": [{"properties": {"show": literal(not transparent), "color": color("#FFFFFF"),
                                       "transparency": literal(0)}}],
        "border": [{"properties": {"show": literal(not transparent), "color": color(BORDER), "radius": literal(9)}}],
    }
    if title:
        items["title"] = [{"properties": {"show": literal(True), "text": literal(title), "fontSize": literal(13),
                                         "fontColor": color(DARK), "fontFamily": literal("Segoe UI Semibold")}}]
    return items


class Page:
    def __init__(self, path, synthetic=False):
        self.path = path
        self.synthetic = synthetic
        self.order = 0

    def visual(self, token, rect, kind, title=None, roles=None, objects=None, sort=None):
        x, y, w, h = rect
        if min(x, y) < 0 or x + w > W or y + h > H:
            raise ValueError(f"{token} exceeds page")
        self.order += 1
        id_ = key(f"{self.path.name}/{token}").hex[:20]
        visual = {"visualType": kind, "visualContainerObjects": frame(title, kind == "textbox")}
        if roles:
            query = {"queryState": {role: {"projections": [project(f) for f in items]} for role, items in roles.items()}}
            if sort:
                field, direction = sort
                query["sortDefinition"] = {"sort": [{"field": project(field)["field"], "direction": direction}],
                                           "isDefaultSort": False}
            visual["query"] = query
        if objects:
            visual["objects"] = objects
        write(self.path / "visuals" / id_ / "visual.json", {
            "$schema": f"{SCHEMA}/item/report/definition/visualContainer/2.9.0/schema.json",
            "name": id_, "position": {"x": x, "y": y, "width": w, "height": h, "z": self.order,
                                       "tabOrder": self.order},
            "visual": visual,
        })

    def text(self, token, text, rect, size, tint=MUTED):
        style = {"fontFamily": "Segoe UI Semibold" if size > 22 else "Segoe UI",
                 "fontSize": f"{size}px", "color": tint}
        self.visual(token, rect, "textbox", objects={"general": [{"properties": {"paragraphs": [
            {"textRuns": [{"value": text, "textStyle": style}], "horizontalTextAlignment": "left"},
        ]}}]})

    def header(self, title, caption):
        self.text("headline", title, (24, 8, 1312, 69), 33, DARK)
        self.text("caption", caption, (24, 79, 1312, 40), 15)

    def filter(self, token, rect, label, field):
        self.visual(token, rect, "slicer", roles={"Values": [field]},
                    objects={"data": properties(mode="Dropdown"), "header": properties(show=True, text=label)})

    def cards(self, entries):
        for i, (title, field, tint) in enumerate(entries):
            self.visual(f"card{i}", (24 + i*332, 213, 316, 100), "card", title, {"Values": [field]},
                        {"labels": [{"properties": {"fontSize": literal(29), "color": color(tint),
                                                   "labelDisplayUnits": literal(1)}}],
                         "categoryLabels": properties(show=False)})

    def chart(self, token, rect, title, measures, category=MONTH_AXIS, kind="lineChart", tint=BATTERY):
        objects = {"legend": properties(show=len(measures) > 1, position="Top", showTitle=False),
                   "categoryAxis": properties(axisType="Scalar", showAxisTitle=False)}
        if len(measures) == 1:
            objects["dataPoint"] = [{"properties": {"defaultColor": color(tint)}}]
        self.visual(token, rect, kind, title, {"Category": [category], "Y": measures},
                    objects, (category, "Ascending"))

    def table(self, token, rect, title, fields, sort=None):
        self.visual(token, rect, "tableEx", title, {"Values": fields}, sort=sort)

    def map(self, token, rect, title, measure, tooltip):
        resource = {"expr": {"ResourcePackageItem": {
            "PackageName": "RegisteredResources", "PackageType": 1, "ItemName": MAP_FILE,
        }}}
        self.visual(token, rect, "shapeMap", title,
                    {"Category": [AGS], "Value": [measure], "Tooltips": [tooltip]}, objects={
            "shape": [{"properties": {
                "datasourceType": literal("file_upload"), "projectionEnum": literal("mercator"),
                "map": {"geoJson": {"type": literal("packaged"), "name": literal(MAP_FILE), "content": resource}},
            }}],
        })


def market_page(page):
    caption = ("Synthetic market inputs · 2022–2025" if page.synthetic else
               "DE–LU day-ahead prices and German PV generation · 2022–2025")
    page.header("German electricity market", caption)
    page.filter("year", (24, 123, 250, 80), "Calendar year", YEAR)
    page.filter("month", (290, 123, 280, 80), "Month", MONTH)
    neg = (MARKET, "Hourly negative price hours")
    n15 = (NATIVE, "Native 15m negative price hours")
    share = (MARKET, "Hourly negative time share")
    price = (MARKET, "Hourly average price")
    pv = (MARKET, "Hourly PV capture price")
    page.cards([("Negative prices · hours", neg, BATTERY), ("Negative time share", share, BATTERY),
                ("Time-weighted price · €/MWh", price, SKY), ("PV capture price · €/MWh", pv, SOLAR)])
    page.chart("neg", (24, 324, 582, 335), "Hours with negative prices · hourly series", [neg], kind="clusteredColumnChart")
    page.chart("price", (622, 324, 714, 335), "Day-ahead and PV capture prices · €/MWh", [price, pv], tint=SKY)
    page.table("q", (24, 681, 1312, 186), "Resolution comparison · native 15-minute series starts October 2025",
               [MONTH, neg, n15, pv, (NATIVE, "Native 15m PV capture price")], (MONTH, "Descending"))
    page.text("foot", "Negative share uses priced hours. Capture price uses PV generation as weights. Hourly and 15-minute results overlap.",
              (24, 893, 1312, 42), 14)


def geography_page(page):
    caption = ("96 illustrative districts · synthetic polygons and capacity" if page.synthetic else
               "96 districts · MaStR snapshot 2 December 2026 · BKG boundaries 1 January 2025")
    page.header("Bavaria PV & battery capacity", caption)
    page.filter("region", (24, 123, 300, 80), "Administrative region", REGION)
    page.filter("district", (340, 123, 395, 80), "District", DIST)
    pv, battery, energy = [(STOCK, m) for m in ("PV gross MWp", "Battery net MW", "Battery usable MWh")]
    page.cards([("Districts", (STOCK, "Districts shown"), DARK), ("Installed PV · MWp gross", pv, SOLAR),
                ("Battery power · MW net", battery, BATTERY), ("Usable storage · MWh", energy, BATTERY)])
    page.map("pvmap", (24, 324, 648, 346), "Installed PV · MWp gross", pv, battery)
    page.map("bessmap", (688, 324, 648, 346), "Usable battery storage · MWh", energy, battery)
    period = (ADDS, "Period")
    page.table("additions", (24, 687, 648, 187), "Commissioned capacity by year",
               [period, (ADDS, "New PV gross MWp"), (ADDS, "New battery net MW"), (ADDS, "New battery usable MWh")],
               (period, "Ascending"))
    page.table("ranking", (688, 687, 648, 187), "District detail",
               [DIST, pv, battery, energy], (pv, "Descending"))
    footer = ("Synthetic polygons and capacities. The sample 2026 additions are year to date." if page.synthetic else
              "2026 additions are partial. Maps show registered capacity. © BKG (2026) dl-de/by-2-0 · Bavaria subset.")
    page.text("foot", footer,
              (24, 898, 1312, 42), 14)


def redispatch_page(page):
    caption = ("Synthetic PV reductions and publication coverage" if page.synthetic else
               "Bavaria PV reductions from SMARD · publication coverage from Netztransparenz")
    page.header("Redispatch & publication coverage", caption)
    page.filter("year", (24, 123, 250, 80), "Calendar year", YEAR)
    page.filter("month", (290, 123, 280, 80), "Month", MONTH)
    published = (TSO, "Published TSO rows")
    days = (TSO, "Days with published starts")
    pv = (STATE, "Bavaria PV reductions GWh")
    page.cards([("Bavaria PV reductions · GWh", pv, SOLAR), ("Months of official Bavaria data", (STATE, "Official Bavaria months"), DARK),
                ("Published TSO rows", published, BATTERY), ("Days with published starts", days, BATTERY)])
    page.chart("bavaria", (24, 324, 690, 322), "Bavaria PV reductions · GWh", [pv], kind="clusteredColumnChart", tint=SOLAR)
    page.chart("tso", (730, 324, 606, 322), "Published TSO rows by month", [published], kind="clusteredColumnChart")
    page.chart("federal", (24, 666, 690, 202), "Germany renewables · reduction GWh by causing network",
               [(NATIONAL, "Transmission-caused GWh"), (NATIONAL, "Distribution-caused GWh")], tint=SKY)
    page.table("coverage", (730, 666, 606, 202), "Netztransparenz export windows",
               [MONTH, (TSO, "Window"), published, days, (TSO, "Days requested")], (MONTH, "Descending"))
    footer = ("Synthetic rows exercise the same publication contract and partial-month handling." if page.synthetic else
              "SMARD through July 2026. Netztransparenz through 2 December 2026. December is partial. TSO rows describe publications.")
    page.text("foot", footer,
              (24, 896, 1312, 42), 14)


def battery_page(page):
    caption = ("Synthetic prices and PV generation · 2 MW / 4 MWh storage" if page.synthetic else
               "5 MWp PV vs. 5 MWp PV + 2 MW / 4 MWh storage · 2022–2025")
    page.header("Battery economics", caption)
    year = (BATTERY_SCENARIO, "Year")
    role = (BATTERY_SCENARIO, "Year role")
    pv, hybrid, uplift, after = [(BATTERY_SCENARIO, field) for field in (
        "PV operating cash", "Hybrid operating cash", "Battery operating uplift", "Battery after capital recovery")]
    page.filter("year", (24, 123, 250, 80), "Calendar year", year)
    page.filter("role", (290, 123, 295, 80), "Year role", role)
    page.cards([("PV operating · €/year", pv, SOLAR), ("Hybrid operating · €/year", hybrid, BATTERY),
                ("Operating uplift · €/year", uplift, BATTERY), ("After capital · €/year", after, SKY)])
    page.chart("cash", (24, 335, 645, 345), "Operating cash flow · €", [pv, hybrid],
               category=year, kind="clusteredColumnChart")
    page.chart("delta", (685, 335, 651, 345), "Difference vs PV only · €", [uplift, after],
               category=year, kind="clusteredColumnChart")
    page.table("results", (24, 701, 1312, 150), "Historical outcomes by year", [year, role, pv, hybrid, uplift, after],
               (year, "Ascending"))
    page.text("foot", "Cards average the selected years. Evaluation: 2024–2025. Calibration: 2023. Retrospective stress: 2022.",
              (24, 886, 1312, 55), 14)


def procurement_page(page):
    caption = ("Synthetic prices, industrial demand, contract and flexibility" if page.synthetic else
               "Physical baseload PPA and load shifting for one synthetic industrial site")
    page.header("Electricity procurement", caption)
    period, strategy = (PROCUREMENT, "Period"), (PROCUREMENT, "Strategy")
    total, delta, unit, p95, hedge, peak, shift = [(PROCUREMENT, field) for field in (
        "Total procurement cost", "Cost vs spot", "Weighted procurement price", "P95 daily cost",
        "Hedged energy share", "Peak import", "Shifted energy")]
    page.chart("unit", (24, 128, 645, 305), "Evaluation 2024–2025 · weighted €/MWh",
               [(PROCUREMENT, "Evaluation unit price")], category=strategy, kind="clusteredColumnChart")
    page.chart("p95", (685, 128, 651, 305), "Evaluation 2024–2025 · P95 €/day",
               [(PROCUREMENT, "Evaluation P95")], category=strategy, kind="clusteredColumnChart", tint=SKY)
    page.filter("period", (24, 470, 300, 80), "Comparison table period", period)
    page.table("results", (24, 565, 1312, 285), "Strategy outcomes by period",
               [period, strategy, total, delta, unit, p95, hedge, peak, shift], (period, "Descending"))
    page.text("foot", "The three strategies use equal demand. P95 is the 95th percentile of daily costs for each displayed period.",
              (24, 886, 1312, 55), 14)


def report_definition(folder, assets, synthetic=False):
    report = folder / f"{NAME}.Report"
    package = report / "StaticResources" / "RegisteredResources"
    package.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(assets / "bavaria_kreise.topojson", package / MAP_FILE)
    file = report / "definition" / "report.json"
    definition = read(file)
    definition["resourcePackages"] = [p for p in definition["resourcePackages"] if p["name"] != "RegisteredResources"]
    definition["resourcePackages"].append({"name": "RegisteredResources", "type": "RegisteredResources", "items": [
        {"name": MAP_FILE, "path": MAP_FILE, "type": "ShapeMap"},
    ]})
    write(file, definition)
    pages = report / "definition" / "pages"
    index_file = pages / "pages.json"
    index = read(index_file)
    original = index["pageOrder"][0]
    template = read(pages / original / "page.json")
    order = [original, *(key(page).hex[:20] for page in ("geography", "redispatch", "battery", "procurement"))]
    for id_, label, creator in zip(order, ("Market", "Bavaria & Grid", "Redispatch", "Battery Economics", "Procurement"),
                                   (market_page, geography_page, redispatch_page, battery_page, procurement_page)):
        path = pages / id_
        write(path / "page.json", {**template, "name": id_, "displayName": label, "width": W, "height": H,
                                  "objects": {"background": [{"properties": {"color": color(BG),
                                                                               "transparency": literal(0)}}]}})
        creator(Page(path, synthetic=synthetic))
    write(index_file, {**index, "pageOrder": order, "activePageName": original})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scaffold", type=Path, required=True)
    p.add_argument("--assets", type=Path, required=True)
    p.add_argument("--data-folder", type=Path, required=True, help="Local default path for Power Query")
    p.add_argument("--synthetic", action="store_true", help="Label the fixture report")
    args = p.parse_args()
    model_definition(args.scaffold / f"{NAME}.SemanticModel", args.data_folder)
    report_definition(args.scaffold, args.assets, synthetic=args.synthetic)
