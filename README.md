# Bavaria Energy Analytics

An independent analytics engineering project on day-ahead electricity prices, installed solar and storage capacity, and procurement decisions in Bavaria. It uses Python, DuckDB and dbt to build shared tables for Power BI and Streamlit.

[German portfolio overview](docs/PORTFOLIO_DE.md) · [Data dictionary](docs/DATA_DICTIONARY.md) · [Source register](data/sources.yml) · [Release guide](docs/RELEASE.md)

## Historical findings

| Question | Historical result | Decision check |
| --- | --- | --- |
| How does time resolution affect negative-price exposure? | In October 2025, the hourly series had 48.00 negative-price hours. The native quarter-hour series had 49.75. | Use the settlement interval that applies to the contract. |
| Where is capacity registered? | The 2 December 2026 MaStR snapshot totals approximately 35.5 GWp gross PV across 96 Bavarian districts and independent cities. | Confirm available connection capacity with the network operator before screening a site. |
| What does greater flexibility change? | In the 2024–2025 replay, the modelled battery added €36,334 per year in operating cash flow. Its incremental result after annualised capital cost was −€197,325 per year. Load shifting saved €61,955 over two years versus spot. The fixed PPA lowered daily cost P95 from €9,171 to €7,851. | Verify site limits, operating assumptions and delivered contract terms before using the scenario results. |

The historical market covers complete years 2022–2025 for the Germany–Luxembourg bidding zone. PV feed-in for the capture-price proxy is Germany-wide. The geographic analysis uses registered capacity. Redispatch is shown at its published geographic and temporal coverage. Financial figures come from the specified scenarios and the 2024–2025 evaluation period.

![Power BI procurement results on the historical evaluation sample](docs/images/historical-procurement-powerbi.png)

## Live demo

[Open the live Streamlit demo](https://bavaria-energy-analytics.streamlit.app/) with synthetic market, capacity, Redispatch and financial values. All four sections are available without signing in. The map uses official names and boundaries for the 96 Bavarian districts and independent cities (1 January 2025). © BKG (2026) dl-de/by-2-0. Bavaria extract with selected attributes. [BKG attribution](https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf) · [Licence](https://www.govdata.de/dl-de/by-2-0)

## Run from a fresh checkout

Use Python 3.12 and [uv](https://docs.astral.sh/uv/). In the project directory, generate the synthetic dataset and run its checks.

```sh
uv sync --locked --extra demo
uv run --locked --extra demo python -X utf8 scripts/build_fixture.py
uv run --locked --extra demo python -X utf8 scripts/check_fixture.py
```

Generation applies the dbt market model, both scenario runners and the shared BI exporter. It covers the 2025 switch to quarter-hour prices and the 25-hour autumn day. In the generated offline fixture, district boundaries, capacities, price series and PV inputs are synthetic. Database files and reports with refreshed data are written under the Git-ignored data/local directory. For a second run, use an empty output directory with --output and pass that directory to the check with --data-root.

**Streamlit on Windows**

```powershell
.streamlit_app
un.ps1 -DataRoot data/local/fixture
```

**Streamlit on macOS or Linux**

```sh
BAVARIA_DATA_ROOT=data/local/fixture uv run --locked --extra demo python -m streamlit run streamlit_app/app.py --server.address 127.0.0.1 --server.headless true --browser.gatherUsageStats false
```

Open [the local dashboard](http://127.0.0.1:8501). The app identifies the synthetic release in its interface.

**Power BI Desktop on Windows**

Open [Bavaria.pbip](powerbi/Bavaria.pbip). Set its DataFolder parameter to the absolute path of data/local/fixture/bi/2026-12-02 and refresh. The two scenario tables resolve sibling directories from the same data root. The bundled report map contains synthetic district shapes. The historical project copy keeps its separate BKG map and refreshable data sources.

## Model lineage

```mermaid
flowchart LR
    A["Market inputs"] --> B["DuckDB staging and dbt marts"]
    G["PV, district and coverage inputs"] --> C["Scenario and geographic tables"]
    B --> C
    B --> D["Versioned BI exports"]
    C --> D
    D --> P["Power BI and DAX"]
    D --> S["Streamlit"]
```

For example, SMARD wholesale prices are normalized to UTC and classified by settlement resolution. The monthly dbt mart stores priced hours, negative hours and the price-energy components of capture price. Both front ends read the same export and calculate ratios within the selected period. The historical release was reconciled on **19 controls** across DuckDB, Power BI Desktop and Streamlit. The CI workflow builds and verifies the synthetic release from a fresh checkout.

## Historical rebuild and data use

The [release guide](docs/RELEASE.md) describes the historical pipeline and verified coverage. Download historical files from their publishers using the [source register](data/sources.yml). The portfolio checkout ships code, synthetic test inputs and aggregate findings. SMARD attribution is **Bundesnetzagentur | SMARD.de**. The official data-use page lists CC BY 4.0 and notes a licensing review for wholesale prices. The original MaStR, BKG, Netztransparenz and PVGIS inputs used for historical runs are maintained separately. [SMARD data use](https://www.smard.de/en/datennutzung)
