## Project findings

**When does flexibility create enough value to pay for itself?** This project measures how the timing of electricity prices affects a solar producer and an industrial buyer in Bavaria.

- **For a solar developer**, it estimates how much additional battery investment a project can support under a specified grid export limit.
- **For a procurement team**, it compares average wholesale cost and expensive-day exposure for spot purchases, a fixed-price power purchase agreement (PPA) and load shifting.
- **For site screening**, the map shows registered solar and storage capacity across Bavaria. Redispatch publications describe curtailment at the geographies they cover. A site assessment also needs confirmed connection capacity and operating constraints.

<!-- year-close:start -->

**Annual update pending.** The current historical market model covers 2022–2025. Once the full 2026 inputs pass validation, 2025 and 2026 will be the headline comparison within the five-year history. The scenarios will be replayed with the same rules to see how the battery investment ceiling, PPA break-even price and tail costs change. The quarterly results and the January–July curtailment comparison are interim evidence.

<!-- year-close:end -->

### What the 2024–2025 analysis found

**Solar earned roughly the same price while wholesale prices rose.** Average day-ahead prices in Germany–Luxembourg rose from **€78.51 to €89.32/MWh**. The price weighted by Germany’s actual solar output moved from **€46.23 to €46.07/MWh**. That is a market-wide proxy for the prices available when solar generates. In this period, the higher market average did little for that price.

**A battery improved operating cash flow. Its capital cost outweighed the gains.** For a modelled 5 MWp solar plant near Straubing, a 2 MW / 4 MWh battery added **€36.3k per year** in operating cash flow. With €2 million of assumed battery CAPEX annualised over 15 years at 8%, the result versus PV alone was **−€197.3k per year**. Under these assumptions, the historical cash flows support about **€311k of incremental CAPEX** from day-ahead shifting alone.

**Load shifting lowered average cost. The PPA reduced exposure on expensive days.** Over two years, flexible spot purchases saved **€62.0k** versus spot after the modelled shifting fee. The plant needed **0.5 MW** of additional import headroom. The fixed block at **€85/MWh** cost **€19.1k more** than spot across both years, while the 95th percentile of daily cost fell from **€9,171 to €7,851**. In 2025 alone, the same PPA saved **€37.9k** versus spot. Across 2024–2025, the PPA broke even at **€83.91/MWh** against spot and **€80.38/MWh** against flexible spot.

The scenarios use historical market prices, a weather-based solar profile and a modelled industrial load. The interactive dashboard sections in the public demo use synthetic values. The findings here describe the historical study and published aggregates.

### What we know about 2026

**Bavarian solar curtailment fell in the available like-for-like window.** From January to July, the SMARD series records **1,369.29 GWh** of PV reductions in 2025 and **1,121.09 GWh** in 2026, a decline of **18.1%**. The figures come from the project’s 2 December snapshot and cover the whole state. The separate MaStR snapshot from 2 December 2026 records about **35.5 GWp of gross PV capacity** across the 96 Bavarian districts and independent cities. [SMARD regional grid data](https://www.smard.de/page/home/topic-article/46/222004/netzengpassmanagement-nach-energietraegern-und-bundeslaendern) · [MaStR](https://www.marktstammdatenregister.de/MaStR/Datendownload)

**The market comparison varies by quarter.** SMARD’s quarterly reports give the following comparisons for Germany–Luxembourg.

| Matching quarter | Mean day-ahead price, 2025 → 2026 | Reported negative-price quarter-hour units, 2025 → 2026 |
| --- | ---: | ---: |
| Q1 | €111.94 → €102.17/MWh | 176 → 172 |
| Q2 | €69.73 → €95.21/MWh | 1,380 → 1,006 |
| Q3 | €82.76 → €125.51/MWh | 544 → 675 |

SMARD reports both years in quarter-hour units. Day-ahead trading switched from hourly to native 15-minute intervals in October 2025. The 2025 comparison quarters use the earlier hourly prices expressed in quarter-hour units. The annual study will use a common hourly basis for 2025 versus 2026.

[SMARD Q1](https://www.smard.de/page/home/topic-article/219708/220298/nettoexport-von-strom-im-ersten-quartal) · [SMARD Q2](https://www.smard.de/page/home/topic-article/219708/221002/erzeugung-und-verbrauch-leicht-gestiegen) · [SMARD Q3](https://www.smard.de/page/home/topic-article/219708/221702/mehr-erzeugung-und-exporte)

<!-- quarterly:start -->
<!-- quarterly:end -->

[Market model](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/PROJECT_METHODS.md#market-model) · [Battery model](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/PROJECT_METHODS.md#battery-model) · [Procurement model](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/PROJECT_METHODS.md#procurement-model) · [2026 year-close checklist](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/PROJECT_METHODS.md#2026-year-close-checklist)
