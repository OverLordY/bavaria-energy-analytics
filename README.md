# Bavaria Energy Analytics

An independent analytics engineering project on day-ahead electricity prices, installed solar and storage capacity, and procurement decisions in Bavaria. It uses Python, DuckDB and dbt to build shared tables for Power BI and Streamlit.

[German portfolio overview](docs/PORTFOLIO_DE.md) · [Data dictionary](docs/DATA_DICTIONARY.md) · [Source register](data/sources.yml) · [Release guide](docs/RELEASE.md)

## Project purpose and findings

When does electricity flexibility justify its cost? The study estimates how much investment a Bavarian solar project can support through battery dispatch and compares average cost and expensive-day exposure for an industrial buyer choosing spot, a fixed-price PPA or load shifting. The capacity map and published Redispatch coverage put those decisions in geographic context.

In the 2024–2025 historical replay, battery dispatch increased operating cash flow, while its capital cost outweighed the gains for the modelled plant. Load shifting reduced average procurement cost and the fixed-price PPA reduced exposure on expensive days. The findings include the break-even thresholds and matching-window evidence available for 2026.

[Project findings and interim 2026 evidence](docs/PROJECT_FINDINGS.md) · [Market model](docs/PROJECT_METHODS.md#market-model) · [Battery model](docs/PROJECT_METHODS.md#battery-model) · [Procurement model](docs/PROJECT_METHODS.md#procurement-model) · [2026 year-close checklist](docs/PROJECT_METHODS.md#2026-year-close-checklist)

![Power BI procurement results on the historical evaluation sample](docs/images/historical-procurement-powerbi.png)

## Live demo

[Open the live Streamlit demo](https://bavaria-energy-analytics.streamlit.app/) at **Project findings**. It presents historical aggregate findings and their sources. The five interactive sections use synthetic market, capacity, Redispatch and financial values. All six sections are available without signing in. The map uses official names and boundaries for the 96 Bavarian districts and independent cities (1 January 2025). © BKG (2026) dl-de/by-2-0. Bavaria extract with selected attributes. [BKG attribution](https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf) · [Licence](https://www.govdata.de/dl-de/by-2-0)

[Day & week prices](https://bavaria-energy-analytics.streamlit.app/?section=Day+%26+week+prices) uses synthetic DE–LU data through 31 December 2026. Choose Day for price quartiles, Week for price ranges or Heatmap for a month of negative-price patterns by delivery day and local hour. The hourly view starts in January 2025 and the native-style 15-minute view on 1 October 2025. The district picker provides local capacity context. The Forchheim household PV example compares exporting surplus with storing it for later use based on the rates and battery efficiency you enter.

## Historical SMARD findings through November 2026

These results use historical DE–LU day-ahead prices through 30 November 2026. Each row compares the same calendar dates and price resolution. Shares use priced delivery time in Europe/Berlin.

| Period and resolution | 2025 | 2026 |
| --- | ---: | ---: |
| January–November, hourly | 573 h (7.15%) | 464 h (5.79%) |
| October–November, native 15-minute | 49.75 h (3.40%) | 1.75 h (0.12%) |

January–November 2026 had **109 fewer hours with negative hourly prices** than the same months of 2025. From noon to 18:00 local time, 17.47% of hours in 2026 were negative, around three times the overall share. The hourly series averages four quarter-hour prices after the 1 October 2025 market change. The native comparison measures every quarter-hour separately. [SMARD on the 15-minute market change](https://www.smard.de/en/15-minute-wholesale-prices-available-218078)

The January–November 2026 audit covered all 8,016 hourly values and 32,064 native quarter-hour values. The direct SMARD export lacked the 96 prices for 21 November. The audit recovered them from the SMARD series archived by Fraunhofer Energy-Charts after an exact match on 192 neighbouring intervals. [SMARD market data](https://www.smard.de/en/downloadcenter/download-market-data) · [Fraunhofer Energy-Charts API](https://api.energy-charts.info/)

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
.\streamlit_app\run.ps1 -DataRoot data/local/fixture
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

The [year-close runner](docs/RELEASE.md#full-year-2026-refresh) prepares the full 2026 comparison against 2025 without changing the original release. The [quarterly workflow](docs/RELEASE.md#quarterly-market-updates-in-2027) adds like-for-like market comparisons in 2027.

The [release guide](docs/RELEASE.md) describes the historical pipeline and verified coverage. Download historical files from their publishers using the [source register](data/sources.yml). The portfolio checkout ships code, synthetic test inputs and aggregate findings. SMARD attribution is **Bundesnetzagentur | SMARD.de**. The official data-use page lists CC BY 4.0 and notes a licensing review for wholesale prices. The original MaStR, BKG, Netztransparenz and PVGIS inputs used for historical runs are maintained separately. [SMARD data use](https://www.smard.de/en/datennutzung)
