# Bavaria Energy Analytics

**Interactive research portal** · [Deutsch](https://overlordy.github.io/bavaria-energy-analytics/?lang=de) · [English](https://overlordy.github.io/bavaria-energy-analytics/?lang=en)

The static portal opens without Streamlit. It combines historical results with clearly labelled synthetic daily prices and district capacities. GitHub Pages rebuilds it from public inputs on changes to the portal or its data.

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25303122.svg)](https://doi.org/10.5281/zenodo.25303122)

**Author** · [Yuriy Yurchak](https://github.com/OverLordY) · Analytics Engineer · [How to cite this project](#citation-and-rights)

An independent analytics engineering project on day-ahead electricity prices, installed solar and storage capacity, and procurement decisions in Bavaria. It uses Python, DuckDB and dbt to build shared tables for Power BI and Streamlit.

[German portfolio overview](docs/PORTFOLIO_DE.md) · [Data dictionary](docs/DATA_DICTIONARY.md) · [Source register](data/sources.yml) · [Release guide](docs/RELEASE.md)

## Project purpose and findings

When does electricity flexibility justify its cost? The study estimates how much investment a Bavarian solar project can support through battery dispatch and compares average cost and expensive-day exposure for an industrial buyer choosing spot, a fixed-price PPA or load shifting. The capacity map and published Redispatch coverage put those decisions in geographic context.

In the 2024–2025 historical replay, battery dispatch increased operating cash flow, while its capital cost outweighed the gains for the modelled plant. Load shifting reduced average procurement cost and the fixed-price PPA reduced exposure on expensive days. The findings include the break-even thresholds and matching-window evidence available for 2026.

[Project findings and interim 2026 evidence](docs/PROJECT_FINDINGS.md) · [Market model](docs/PROJECT_METHODS.md#market-model) · [Battery model](docs/PROJECT_METHODS.md#battery-model) · [Procurement model](docs/PROJECT_METHODS.md#procurement-model) · [2026 year-close checklist](docs/PROJECT_METHODS.md#2026-year-close-checklist)

![Power BI procurement results on the historical evaluation sample](docs/images/historical-procurement-powerbi.png)

## Live demo

[Open the live Streamlit demo](https://bavaria-energy-analytics.streamlit.app/) at **Project findings**. It presents historical aggregate findings and their sources. The interactive sections use synthetic market, solar irradiance, capacity, Redispatch and financial values. The annual page also shows January–November historical market aggregates. The public demo is available without signing in. The map uses official names and boundaries for the 96 Bavarian districts and independent cities (1 January 2025). © BKG (2026) dl-de/by-2-0. Bavaria extract with selected attributes. [BKG attribution](https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf) · [Licence](https://www.govdata.de/dl-de/by-2-0)

[2026 vs 2025](https://bavaria-energy-analytics.streamlit.app/?section=2026+vs+2025) shows observed SMARD monthly totals and data coverage for every month from January through November in 2025 and 2026. The same page includes a labelled synthetic full-year example for electricity prices, Forchheim irradiance, battery storage and procurement.

[Day & week prices](https://bavaria-energy-analytics.streamlit.app/?section=Day+%26+week+prices) uses synthetic DE–LU data through 31 December 2026. Choose Day for price quartiles, Week for price ranges or Heatmap for a month of negative-price patterns by delivery day and local hour. The hourly view starts in January 2025 and the native-style 15-minute view on 1 October 2025. The district picker provides local capacity context. Bavaria shares the DE–LU day-ahead price for each delivery interval. The Forchheim household PV example compares exporting surplus with storing it for later use based on the rates and battery efficiency you enter.

[Solar overlap](https://bavaria-energy-analytics.streamlit.app/?section=Day+%26+week+prices&price_period=Solar+overlap) uses synthetic hourly DE–LU prices and a synthetic irradiance profile for 2025 and 2026. A monthly heatmap uses orange for irradiance and purple outlines for negative prices. The weather location is Neunkirchen am Brand in Forchheim district. The synthetic profile uses the solar elevation and a repeating cloud pattern that is independent of the price values.

[Price drivers](https://bavaria-energy-analytics.streamlit.app/?section=Day+%26+week+prices&price_period=Price+drivers) compares eight combinations of solar, wind and grid demand using synthetic hourly inputs for the full 2025 and 2026 calendar years. Each tile shows the negative-price share and its numerator and denominator. Switch between German PV and Forchheim irradiance, choose all hours or 12:00–18:00, and expand the hourly table to inspect an individual delivery day.

[Residual load and negative prices](https://bavaria-energy-analytics.streamlit.app/?section=Day+%26+week+prices&price_period=Price+drivers#residual-load-and-negative-prices) groups the synthetic hourly prices by residual load over the same two full years. It uses the existing synthetic generation and demand inputs and calculates residual load per hour. The view shows both the highest negative-price share and the band with the most negative-price hours.

[Monthly and hourly changes](https://bavaria-energy-analytics.streamlit.app/?section=Day+%26+week+prices&price_period=Price+drivers#monthly-and-hourly-changes) compares matching periods across the full synthetic 2025 and 2026 calendar years. Switch between negative-price share and mean residual load. The month-by-hour heatmap shows the change from 2025 to 2026, and the details table gives both years' values and hour counts. Monthly and hour-of-day summaries are available separately.

[Quarterly updates](https://bavaria-energy-analytics.streamlit.app/?section=Quarterly+updates) compares synthetic Q1 2027 with Q1 2026. It shows hourly negative prices by month, daily Forchheim irradiance and German residual load, and a month-by-hour heatmap with both years' denominators. Each window contains 2,159 matched delivery hours.

### Negative-price early warning

[Open Negative-price early warning 4.0](https://bavaria-energy-analytics.streamlit.app/?section=Negative-price%20early%20warning). **4.0 · 2026 validation** opens by default with synthetic Price drivers data, frozen synthetic thresholds and a simulated four-day weather outage. Select **4.0 · Weather & generation** for 2025. Choose a calibration target and a delivery date to see hourly residual load, the alert threshold, weather inputs and monthly errors. The synthetic 2025 demo uses 12 simulated weather profiles and the same synthetic prices as 3.0. Its 51 negative hours follow calendar rules independent of the simulated weather. At the 87.5% setting the demo detects 40 of 51 hours with 930 false alerts. See the historical results below for the actual market comparison.

#### Validation for January–November 2026

**The frozen 4.0 model detected 39 more negative hours but raised 19 more false alerts than 3.0.** It exceeded 80% recall while missing the goal of fewer false alerts. The models reproduced all 8,760 hourly decisions per setting for 2025 before scoring 2026 without refitting or threshold changes.

| Historical model | Detected | False alerts | Missed | Recall | Precision |
| --- | ---: | ---: | ---: | ---: | ---: |
| 3.0 fixed logistic | 349 | 355 | 100 | 77.73% | 49.57% |
| 4.0 primary · 87.5% target, 11.62 GW | 388 | 374 | 61 | 86.41% | 50.92% |
| 4.0 alternative · 85% target, 10.31 GW | 372 | 296 | 77 | 82.85% | 55.69% |

Both models use the same **7,920 of 8,016 hours** (98.80%), including 449 of 464 negative hours. Missing archived ICON-EU forecasts excluded 96 delivery hours from 7 April 14:00 through 11 April 13:00 CEST, including 15 negative hours. The market series includes 24 prices recovered via Fraunhofer Energy-Charts on 21 November. The pre-existing 85% alternative met both goals. Choosing it after seeing these results would require a fresh test period. This retrospective comparison uses revised historical inputs where applicable. Only aggregate findings are published here.

#### Historical weather backtest for 2025

Across **8,760 DE–LU delivery hours**, the 87.5% calibration setting detected **470 of 573** negative hours (82.02% recall, 58.68% precision). False alerts fell from **528 to 331** versus the 3.0 extended logistic model, a **37.3%** reduction. On nationwide German holidays they fell from 70 to 9.

| Model / 2024 recall target | Residual load threshold (GW) | Detected | False alerts | Missed | 2025 recall |
| --- | ---: | ---: | ---: | ---: | ---: |
| 3.0 logistic + calendar | — | 469 | 528 | 104 | 81.85% |
| 4.0 · 80% | 8.72 | 404 | 184 | 169 | 70.51% |
| 4.0 · 85% | 10.31 | 440 | 248 | 133 | 76.79% |
| 4.0 · 87.5% | 11.62 | 470 | 331 | 103 | 82.02% |
| 4.0 · 90% | 12.65 | 488 | 402 | 85 | 85.17% |

**Exploratory result.** The 87.5% setting was added after inspecting the first three 2025 results. Only that setting met the goal of fewer than 400 false alerts at ≥80% recall. The 2026 comparison above tests this choice. The training period and model also changed, so the difference cannot be attributed to weather alone.

Three LightGBM regressors estimate German demand, PV and combined wind generation using [SMARD](https://www.smard.de/) targets. The alert fires when forecast demand minus PV and wind is at or below the threshold. Historical inputs include radiation, 100 m wind and 2 m temperature from DWD ICON-EU via [Open-Meteo Previous Runs](https://open-meteo.com/en/docs/previous-runs-api) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), aggregated from 12 German locations. The nominal 48-hour lead precedes the 10:00 Berlin decision time on the previous day. The archive does not verify exact publication times or original SMARD data revisions.

Thresholds use five held-out two-month blocks with a seven-day buffer across March–December 2024 (7,344 hours). Training folds can include later 2024 months. Final models trained on those ten months and were evaluated on 2025. Mean absolute residual-load error was 4.13 GW. Only aggregates from this study are published. To regenerate and verify the synthetic comparison after building the fixture, run `uv run --locked --extra demo --extra warning python scripts/check_warning_v4.py`. Add `--write` to replace the demo outputs.

#### Version 3.0 · model comparison

**3.0 · Model comparison** lets you compare LightGBM, Random Forest and extended logistic regression with the 2.0 High sensitivity baseline. Change the threshold policy and inspect errors by weekday, holiday coverage or individual holiday. The demo uses synthetic prices for 2025 and a real German holiday calendar. Its calendar-driven price dips can produce different model rankings from historical SMARD data.

#### Historical model comparison for 2025

The goal was to catch at least 80% of 573 negative hours with fewer than 594 false alerts across 8,760 DE–LU delivery hours. At the same calibrated probability cutoff as 2.0 (12.26%, rounded), **extended logistic regression detected nine more hours and issued 66 fewer false alerts (−11.1%)**. It was the only challenger to meet both targets in the evaluated settings.

| Historical model | Detected | False alerts | Missed | Recall |
| --- | ---: | ---: | ---: | ---: |
| 2.0 High sensitivity | 460 | 594 | 113 | 80.28% |
| LightGBM | 427 | 529 | 146 | 74.52% |
| Random Forest | 456 | 645 | 117 | 79.58% |
| Extended logistic regression | 469 | 528 | 104 | 81.85% |

**The annual gain masks a holiday problem.** Monday false alerts fell from 177 to 29, but those on nationwide holidays rose from 7 to 70. These groups overlap. The calendar counts affected states equally across 16 German states and excludes municipal exceptions. Prices remain common to the bidding zone.

Training used 2022–2023. Platt calibration and threshold estimation used 2024. The trees share weekday flags, holiday counts for adjacent days, calendar features, lagged residual load and earlier day-ahead prices. The extended logistic model adds working-day transitions, hour interactions and tighter price clipping, so the gain cannot be attributed to holidays alone. We explored the extended model and shared cutoff after examining the 2025 tree results. Independent evaluation on 2026 is pending.

The other policies maximise F2 or target 80% recall on 2024. With the latter, LightGBM reached 84.99% recall on 2025 but issued 934 false alerts. Random Forest reached 86.56% with 995 false alerts. After building the synthetic fixture, run `uv run --locked --extra demo --extra warning python scripts/check_warning_v3.py` to refit and verify all 27 model, threshold and grouping combinations. Cloud reads the precomputed synthetic outputs.

#### Version 2.0 · calibrated replay

Select **2.0 · Calibrated replay**. Choose a delivery date and switch between Conservative, Balanced and High sensitivity. **Hourly replay** compares calibrated probabilities with the selected threshold. **Error analysis** groups false alerts and misses by month, Berlin hour or weekday and includes a CSV download. **Probability calibration** compares forecast probabilities with observed frequencies and shows the number of hours behind each point. The demo uses **synthetic 2025 data** with 51 negative hours and calendar-driven price dips.

#### Historical SMARD results for 2025

In the separate historical replay, **573 of 8,760 DE–LU hourly prices were negative**. Compared with the residual-load rule, High sensitivity caught **43 more negative hours** while issuing **426 fewer false alerts (−41.8%)**. Balanced had the highest F1. Conservative produced the fewest false alerts but missed 291 negative hours.

| Rule or mode | Correct alerts | False alerts | Missed hours | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Berlin month × hour | 325 | 872 | 248 | 27.2% | 56.7% | 0.367 |
| Forecast residual load | 417 | 1,020 | 156 | 29.0% | 72.8% | 0.415 |
| Logistic · Conservative | 282 | 179 | 291 | 61.2% | 49.2% | 0.545 |
| Logistic · Balanced | 337 | 250 | 236 | 57.4% | 58.8% | 0.581 |
| Logistic · High sensitivity | 460 | 594 | 113 | 43.6% | 80.3% | 0.565 |

#### Calibration and errors on historical data

Platt scaling fitted on 2024 logits raised the mean forecast from **5.24% to 5.92%** against an observed frequency of **6.54%** in 2025. Applying the same increasing transformation to each threshold preserved every alert. Calibration improved probability estimates without changing the false-alert counts above.

| Historical metric · lower is better | Raw | Calibrated |
| --- | ---: | ---: |
| Brier score | 0.03799 | 0.03694 |
| Log loss | 0.12813 | 0.12536 |
| Expected calibration error (percentage points) | 1.298 | 0.988 |

Expected calibration error fell by **23.9%**. It weights the absolute forecast–frequency gap in each of ten equal-width bands by its hour count. Only four hours reached the 90–100% band, so evidence for very high probabilities is limited. The synthetic demo has a different distribution. Its Brier score increased slightly while log loss and calibration error decreased.

In **High sensitivity**, September had the most false alerts of any month (92 of 130 alerts) and the most misses (22 of 60 negative hours). Across the year, 12:00–13:00 Berlin time had the highest hourly counts for both errors (79 false alerts and 13 misses). Mondays produced 177 false alerts out of 210 alerts. Wednesdays had the most misses, 28 of 61 negative hours. These views overlap and their counts cannot be added.

#### Replay method

The baselines use the historical negative-price rate by Berlin month and hour, or a linear forecast of demand minus German wind and solar generation. Logistic regression uses residual load 48 and 168 UTC hours earlier, delivery hour, weekend and Sunday flags, seasonality and earlier day-ahead prices. Prices come from the same local hour on the preceding day and 168 hours earlier. The model averages repeated local hours, substitutes the weekly price for a missing hour and clips price inputs to −50 through 150 €/MWh.

Training and scaling used 2022–2023. Thresholds were fixed on 2024 by maximising F0.5, F1 and F2 respectively for the three modes and F1 for the baselines. We compared variants on 2025, so these results are exploratory. The 2026 data remain separate. From October 2025 the hourly target averages four quarter-hour prices.

The replay assumes a decision at 10:00 Berlin time the day before delivery and an hour of publication delay after each input interval. Historical exports may include later revisions. This test cannot establish what an operator saw in real time. Only synthetic hourly data ship with the demo. After building the fixture, run `uv run --locked --extra demo python scripts/check_early_warning.py` to reproduce and verify it.

### Battery Decision Lab

[Battery Decision Lab](https://bavaria-energy-analytics.streamlit.app/?section=Battery%20Decision%20Lab) replays synthetic 2025 across 56 combinations of usable battery capacity and grid export limit. The heatmap shows the maximum incremental CAPEX supported by each case. The controls show the selected case in euros and euros per usable kWh, with a CSV export.

### What the actual 2025 replay showed

The historical replay uses all **8,760 hourly DE–LU SMARD prices** for 2025 and a **modelled 5 MWp PV profile near Straubing** from PVGIS. Each cell compares PV plus storage with PV alone at the same export limit. Only the aggregate results below are shared here.

| Usable battery capacity | Export limit | Supported incremental CAPEX |
| --- | --- | ---: |
| 4 MWh | 4 MW | €376,805 |
| 4 MWh | 2 MW | €639,938 |
| 5 MWh | 2 MW | €697,584 |

At 4 MWh and 4 MW, the battery added **€44,022 of operating cash flow** in 2025, supporting about **€94 per usable kWh** against the modelled **€500/kWh** cost. At a 2 MW export limit, moving from 4 to 5 MWh raised supported CAPEX by about €58,000. Moving beyond 5 MWh added no value on the tested grid under the fixed 2 MW charge/discharge rates and daily emptying rule. These thresholds annualise one year of operating uplift over 15 years at 8% and cover PV-only charging and day-ahead dispatch. They describe the modelled cases and do not estimate the value of securing a different grid connection. The full-year 2026 replay will follow after the year closes. [Battery methodology](docs/PROJECT_METHODS.md#battery-model)

## Historical SMARD findings through November 2026

These results use historical DE–LU day-ahead prices through 30 November 2026. Each row compares the same calendar dates and price resolution. Shares use priced delivery time in Europe/Berlin.

| Period and resolution | 2025 | 2026 |
| --- | ---: | ---: |
| January–November, hourly | 573 h (7.15%) | 464 h (5.79%) |
| October–November, native 15-minute | 49.75 h (3.40%) | 1.75 h (0.12%) |

January–November 2026 had **109 fewer hours with negative hourly prices** than the same months of 2025. From noon to 18:00 local time, 17.47% of hours in 2026 were negative, around three times the overall share. The hourly series averages four quarter-hour prices after the 1 October 2025 market change. The native comparison measures every quarter-hour separately. [SMARD on the 15-minute market change](https://www.smard.de/en/15-minute-wholesale-prices-available-218078)

The January–November 2026 audit covered all 8,016 hourly values and 32,064 native quarter-hour values. The direct SMARD export lacked the 96 prices for 21 November. The audit recovered them from the SMARD series archived by Fraunhofer Energy-Charts after an exact match on 192 neighbouring intervals. [SMARD market data](https://www.smard.de/en/downloadcenter/download-market-data) · [Fraunhofer Energy-Charts API](https://api.energy-charts.info/)

### Observed SMARD comparison for January–November

| Month | Expected hours per year | Direct prices 2025 | Negative hours 2025 | Direct prices 2026 | Recovered hours 2026 | Verified hours 2026 | Negative hours 2026 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| January | 744 | 744 | 14 | 744 | 0 | 744 | 2 |
| February | 672 | 672 | 0 | 672 | 0 | 672 | 7 |
| March | 743 | 743 | 30 | 743 | 0 | 743 | 33 |
| April | 720 | 720 | 75 | 720 | 0 | 720 | 123 |
| May | 744 | 744 | 129 | 744 | 0 | 744 | 77 |
| June | 720 | 720 | 141 | 720 | 0 | 720 | 49 |
| July | 744 | 744 | 12 | 744 | 0 | 744 | 79 |
| August | 744 | 744 | 64 | 744 | 0 | 744 | 54 |
| September | 720 | 720 | 60 | 720 | 0 | 720 | 38 |
| October | 745 | 745 | 48 | 745 | 0 | 745 | 2 |
| November | 720 | 720 | 0 | 696 | 24 | 720 | 0 |
| **January–November** | **8,016** | **8,016** | **573** | **7,992** | **24** | **8,016** | **464** |

The direct export lacked **24 hours on 21 November 2026**. The SMARD series archived by Fraunhofer Energy-Charts supplied all 96 quarter-hour prices and each was positive. The 192 overlapping quarter-hour prices on 20 and 22 November agreed with the direct export. [Bundesnetzagentur | SMARD.de](https://www.smard.de/en/downloadcenter/download-market-data/) · [Fraunhofer Energy-Charts](https://api.energy-charts.info/)

### Historical solar overlap near Forchheim

The historical study paired the SMARD hourly zonal price with satellite-derived global horizontal irradiance from EUMETSAT SARAH-3 near Neunkirchen am Brand. The data matched for all 16,776 hourly intervals from January 2025 through November 2026. The table compares January–November in both years with the same 300 W/m² descriptive threshold. [SMARD market data](https://www.smard.de/en/downloadcenter/download-market-data) · [EUMETSAT SARAH-3](https://doi.org/10.5676/EUM_SAF_CM/SARAH/V003) · [Archive timestamp convention](https://open-meteo.com/en/docs/satellite-radiation-api)

| January–November | 2025 | 2026 |
| --- | ---: | ---: |
| Negative-price hours | 573 | 464 |
| Negative-price hours with irradiance ≥300 W/m² | 440 | 420 |
| Share of negative-price hours with irradiance ≥300 W/m² | 76.79% | 90.52% |

The overlap fell by 20 hours and its share rose by 13.73 percentage points. From 12:00 to 18:00 in 2026, 325 of 1,056 hours with irradiance at or above 300 W/m² had negative prices (30.8%). Below that threshold, 25 of 948 hours had negative prices (2.6%). The comparison measures the coincidence of local sunshine and the zonal price. Assessing price drivers also requires wind, demand and other market conditions.

### Historical solar, wind and demand

The analysis paired 8,016 hourly DE–LU day-ahead prices with German PV, onshore and offshore wind, and grid demand in each January–November window. Both years use pooled quartiles. High solar and wind begin at 16.82 GW and 21.76 GW respectively, and low demand is grid load at or below 45.65 GW. [SMARD on generation and grid load](https://www.smard.de/page/en/wiki-article/5884/105426)

| Conditions | January–November 2025 | January–November 2026 |
| --- | ---: | ---: |
| High PV, high wind, low demand | 3/3 (100%) | 16/23 (69.6%) |
| High PV, wind below the upper quartile, low demand | 169/280 (60.4%) | 174/318 (54.7%) |
| High PV, high wind, demand above the lower quartile | 81/189 (42.9%) | 87/288 (30.2%) |

High PV and wind with low demand had the highest observed share, on only 3 and 23 hours respectively. Among combinations observed for at least 30 hours in **each** year, high PV and low demand with wind below the upper quartile led in both years. Using high Forchheim irradiance in place of high German PV for that combination gives 159/299 hours (53.2%) in 2025 and 171/320 (53.4%) in 2026. These are historical co-occurrences of zonal prices and power conditions.

### Historical residual load and negative prices

Residual load is German grid demand minus German PV, onshore wind and offshore wind, measured in GW. The comparison pairs each hour with the DE–LU day-ahead price and uses the same fixed bands for both years. It covers 8,016 priced hours in each January–November window. Each range includes its lower bound and excludes its upper bound. [SMARD definition of residual load](https://www.smard.de/page/en/wiki-article/6138/6036/electricity-consumption)

| Residual load (GW) | January–November 2025 | January–November 2026 |
| --- | ---: | ---: |
| Below −10 | 0 hours | 49/50 (98.0%) |
| −10 to below −5 | 28/28 (100%) | 143/191 (74.9%) |
| −5 to below 0 | 153/174 (87.9%) | 176/385 (45.7%) |
| 0 to below 5 | 228/376 (60.6%) | 70/375 (18.7%) |
| 5 to below 10 | 136/434 (31.3%) | 24/465 (5.2%) |
| 10 to below 15 | 25/549 (4.6%) | 2/475 (0.4%) |
| 15 to below 20 | 3/656 (0.5%) | 0/614 (0%) |
| 20 or above | 0/5,799 (0%) | 0/5,461 (0%) |

The highest observed share was 28 of 28 hours from −10 to below −5 GW in 2025 and 49 of 50 hours below −10 GW in 2026. By count, the peak moved from 228 negative-price hours in the 0 to below 5 GW band in 2025 to 176 in the −5 to below 0 GW band in 2026. No hourly price was negative at a residual load of 20 GW or more in either window.

### Historical changes by month and hour

The comparison uses matched January–November windows, with 8,016 priced hours per year. Hours use Europe/Berlin local time, including both deliveries in the repeated autumn hour. Changes are 2026 minus 2025. The table shows the largest change by absolute size for each breakdown and metric.

| Breakdown | Negative-price share | Mean residual load |
| --- | --- | --- |
| Month | June, −12.78 percentage points (141/720 to 49/720 hours) | July, −6.56 GW (27.22 to 20.66 GW) |
| Hour of day | 15:00, −6.89 percentage points (83/334 to 60/334 hours) | 12:00, −4.85 GW (18.02 to 13.17 GW) |
| Month × hour | June at 15:00, −56.67 percentage points (21/30 to 4/30 hours) | July at 12:00, −14.14 GW (13.78 to −0.36 GW) |

At 15:00 in June, the negative-price share fell from 70.00% to 13.33%, while mean residual load rose by 0.21 GW. At 12:00 in July, negative-price hours increased from 2 to 13 out of 31 and mean residual load fell below zero.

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

1. Clone the repository into a new folder. From the repository root, run `uv sync --locked --extra demo` and `uv run --locked --extra demo python -X utf8 scripts/build_fixture.py` to prepare the synthetic source files.
2. Open [Bavaria.pbip](powerbi/Bavaria.pbip) in Power BI Desktop. Open **Home → Transform data**. In Power Query, go to **Home → Manage Parameters** and set `DataFolder` to the absolute path of `data/local/fixture/bi/2026-12-02` in your clone. Select **Close & Apply**.
3. In Power BI Desktop, select **Home → Refresh** and wait for it to finish. Open **2026 vs 2025 · SMARD**, then save the project with **Ctrl+S**. If prompted to upgrade the semantic model to TMDL, choose **Don't upgrade** to keep the repository's model format.
4. Close Power BI Desktop and reopen the same local `Bavaria.pbip`. On **2026 vs 2025 · SMARD**, confirm that the chart and coverage table show January through November and that the Fraunhofer note records the 24 recovered hours on 21 November 2026. A second **Refresh** is unnecessary because the saved project has a local data cache. Each new clone needs the first refresh and save.

The two scenario tables resolve sibling directories from the same data root. The bundled report map contains synthetic district shapes. The historical project copy keeps its separate BKG map and refreshable data sources.

On **2026 vs 2025**, compare 16 annual metrics for prices, solar, storage and procurement, then inspect negative-price hours for each month in both years. The 24 chart points and both years’ priced-hour counts come from the same verified synthetic release as the [Streamlit annual comparison](https://bavaria-energy-analytics.streamlit.app/?section=2026+vs+2025). The demo shows 51 negative-price hours in 2025 and 42 in 2026. Each year has 8,760 priced hourly intervals.

The report uses its embedded synthetic release by default. After year close, `scripts/run_year_close_2026.py` prepares the same verified release used by local Streamlit. In Power Query, set `AnnualComparisonFolder` once to the absolute path of `data/local/powerbi-annual/2026-vs-2025`. After `power_bi` is **ready**, run **Home → Refresh** to load the prepared release. If a month has a zero-height bar, it has zero negative-price hours. All priced hours are checked during release validation. [Annual refresh guide](docs/YEAR_CLOSE_2026_UK.md#річні-висновки-в-power-bi)

Open **2026 vs 2025 · SMARD** for the same eleven historical months shown in Streamlit. The page embeds the [published monthly summary](data/demo/observed/2026-vs-2025/monthly_summary.json) and shows direct SMARD coverage alongside the 24 hours recovered through Fraunhofer Energy-Charts.

To regenerate both annual comparison pages, run:

```text
uv run --locked --extra demo python -X utf8 ingestion/add_power_bi_annual.py
uv run --locked --extra demo python -X utf8 ingestion/add_power_bi_observed.py
```

GitHub Actions checks the synthetic annual refresh on Windows and Ubuntu, including the snapshot, source checksums, monthly coverage and repeatability. It also regenerates both comparison pages and checks that they match the committed report.

### Load the 12 observed SMARD months after the 2026 close

1. From the local project root, run `uv run --locked --extra demo python -X utf8 scripts/run_year_close_2026.py` in historical mode. In `data/local/year-close/automation_status.json`, check that `observed_smard.status` is `ready`, `data_status` within `observed_smard` is `historical`, `months` is `12`, and `through` is `2026-12-31`. If the step is still waiting or needs a retry, keep using the last verified snapshot until the source data pass the checks.
2. In **local Streamlit**, open or reload **2026 vs 2025**. The observed comparison automatically reads the verified monthly snapshot. Confirm that January through December appear for both years and that the Fraunhofer note is visible.
3. In **Power BI Desktop**, set `AnnualComparisonFolder` once in Power Query to the absolute path of `data/local/powerbi-annual/2026-vs-2025`. Run **Home → Refresh**, check the same twelve months and the Fraunhofer note on **2026 vs 2025 · SMARD**, then save the report.

The runner writes the shared snapshot to `data/local/powerbi-annual/2026-vs-2025/observed_month_comparison.json` once the market baseline is verified. Public Streamlit displays the monthly summary published in this repository. [Year-close guide](docs/YEAR_CLOSE_2026_UK.md#помісячний-блок-smard-після-закриття-року)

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

The annual runner builds the 2026 comparison against 2025 in one execution, including both financial scenarios, Forchheim irradiance and Price drivers. The GitHub Actions matrix rehearses the full run with synthetic inputs on Windows and Ubuntu. [Release guide](docs/RELEASE.md#full-year-2026-refresh) · [Ukrainian runbook](docs/YEAR_CLOSE_2026_UK.md) · [Scheduled quarterly workflow](docs/RELEASE.md#scheduled-local-quarterly-run)

The [release guide](docs/RELEASE.md) describes the historical pipeline and verified coverage. Download historical files from their publishers using the [source register](data/sources.yml). The portfolio checkout ships code, synthetic test inputs and aggregate findings. SMARD attribution is **Bundesnetzagentur | SMARD.de**. The official data-use page lists CC BY 4.0 and notes a licensing review for wholesale prices. The original MaStR, BKG, Netztransparenz and PVGIS inputs used for historical runs are maintained separately. [SMARD data use](https://www.smard.de/en/datennutzung)

## Citation and rights

Suggested citation

> Yurchak, Y. (2026). *Bavaria Energy Analytics* (6e5e8e4) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.25303123

[All archived versions](https://doi.org/10.5281/zenodo.25303122) · The citation above refers specifically to the December 16, 2026 snapshot.

Include the commit SHA when citing a specific analysis. See [CITATION.cff](CITATION.cff) for machine-readable metadata. Cite the original [data providers](data/sources.yml) separately when referencing their data.

© 2026 Yuriy Yurchak. All rights reserved for the author's original code, text and visualizations. No open-source license is granted. For reuse beyond what applicable law or GitHub's terms permit, please obtain permission from the author. Third-party data, maps, software and other materials retain their respective terms.

### Year-close integrity and corrections

The annual runner checks nested BI, battery and procurement hashes before accepting an archive. The bundled synthetic Streamlit preview checks its own compact inventory. A successful core close (`complete`) is separate from historical regional coverage (`regional_data` and `reporting_ready`). Review pending MaStR, TSO and SMARD months before reporting. Missing PVGIS profiles leave the quarterly baseline available for a retry.

For revised inputs, run `scripts/run_year_close_2026.py --reissue YYYY-MM-DD` with a newer, non-future date and the refreshed input paths. Keep the original archive. Subsequent default runs resume the newest release. Check both snapshot IDs and the status JSON before publication.

CI exercises 56 battery configurations, 8,760 synthetic 2026 warning hours with a deliberate 96-hour forecast gap, and rejection of altered nested outputs. The historical frozen model files remain local.
