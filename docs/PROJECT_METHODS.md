# Project methods

Bavaria Energy Analytics uses SQL models in dbt and DuckDB to create common reporting tables for Streamlit and Power BI. The results are designed for site screening and scenario comparison. Historical market prices, observed registry and grid aggregates, and modelled project economics have distinct sources and coverage.

[Project findings](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/PROJECT_FINDINGS.md) · [Data dictionary](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/DATA_DICTIONARY.md) · [Source register](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/data/sources.yml)

## Market model

- SMARD day-ahead prices cover the Germany–Luxembourg bidding zone. PV feed-in, wind and load series have their own source geographies. The original historical release covers 2022–2025.
- Data are joined on UTC delivery intervals and grouped by the Europe/Berlin calendar. The hourly mart retains actual hourly prices and averages the four native 15-minute prices from 1 October 2025. The native quarter-hour mart is separate.
- Wholesale price is time-weighted. The PV capture-price proxy weights the day-ahead price by actual German PV generation in each interval. Negative-price share uses priced duration as its denominator. The monthly marts retain the inputs to those ratios so readers can aggregate consistently.
- In the October 2025 pilot, the hourly series gave 48.00 negative-price hours and the native series gave 49.75. The July 2026 curtailment cutoff refers to the project’s separate SMARD Redispatch snapshot. State totals and the district capacity map support different geographic questions.

[SMARD market downloads](https://www.smard.de/en/downloadcenter/download-market-data/) · [Market SQL models](https://github.com/OverLordY/bavaria-energy-analytics/tree/main/analytics/models)

## Battery model

- Compare a 5 MWp PV plant with and without a 2 MW battery with 4 MWh of usable stored energy. Both cases use the same hourly weather-based PV profile, historical prices and 4 MW grid export limit. The battery charges from PV and returns to zero stored energy overnight. Modelled AC round-trip efficiency is 85%.
- Battery CAPEX is €2 million, fixed OPEX is €30,000 a year and wear costs €5 per discharged MWh. Capital recovery uses a 15-year horizon and an 8% rate. Operating uplift accounts for foregone direct PV sales, losses, wear and fixed OPEX. The break-even CAPEX is the upfront amount whose annual equivalent equals that uplift.
- The dispatch rule was calibrated on 2023 and evaluated on 2024–2025. The 2022 replay is a retrospective stress comparison. The evaluated revenue stream is day-ahead export. Site-specific connection terms, revenue from other markets and financing require separate inputs.

[Battery assumptions](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/scenarios/bankability_assumptions.json) · [Battery model code](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/scenarios/run_bankability.py)

## Procurement model

- All three cases use the same modelled consumption. The PPA covers a physical 1 MW block at €85/MWh and remaining demand settles at spot. The flexibility case can shift up to 2 MWh per eligible weekday, at €5 per shifted MWh, within the defined operating windows and a 3.5 MW import cap.
- Compare total wholesale cost, demand-weighted €/MWh and the 95th percentile of daily costs (P95). Recalculate P95 from the underlying daily observations for each comparison window. The break-even PPA price equates the modelled wholesale cost with the alternative.
- This is a wholesale procurement comparison. Tariffs, peak-demand charges, taxes and supplier terms require site-level inputs. Compare equal delivered MWh and show the extra peak import alongside the cost savings.

[Procurement assumptions](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/scenarios/procurement_assumptions.json) · [Procurement model code](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/scenarios/run_procurement.py)

## 2026 year-close checklist

1. **Close the market ingestion.** After 31 December 2026, download and version the full SMARD inputs using the existing history command below. Verify **43,824 hourly intervals** for 2022–2026 and **43,876 native quarter-hour intervals** from 1 October 2025 to 31 December 2026, using Europe/Berlin calendar bounds. Check coverage by source and compare annual controls with the SMARD review once published.
2. **Update the other source windows.** Record the MaStR snapshot date separately from the commissioning-year cutoff. Track SMARD state-level Redispatch and Netztransparenz operator coverage separately. Retain the same geography and measure when comparing 2025 and 2026. If a source still lacks months, report the common observed window with the cutoff.
3. **Run an independent 2026 scenario check.** Use the year-close runner with a verified 2026 site PV profile. Apply the 2023 dispatch and shifting rules with the same cost and physical assumptions used for 2025. Validate energy balance and matched demand. Keep any updated technology prices or tariffs in a separate sensitivity. Use a common hourly basis for the annual comparison and a separately labelled native 15-minute comparison for matched windows from Q4 2025 onward.
4. **Publish the evidence.** Review the generated aggregate draft and apply it to [PROJECT_FINDINGS.md](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/PROJECT_FINDINGS.md) with the source dates, like-for-like 2025–2026 results, battery CAPEX ceiling and PPA parity versus each comparator. Check the findings tab and the GitHub page together. For a dashboard data release, reconcile the new historical marts in Power BI and Streamlit and regenerate the public synthetic fixture separately.

Run the market step after the year closes. It reuses the saved 2022–2025 inputs when present.

~~~sh
uv run --locked python ingestion/run_smard.py history --from-year 2022 --through-year 2026
~~~

[Historical rebuild guide](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/RELEASE.md) · [SMARD data use](https://www.smard.de/en/datennutzung)

The year-close runner builds the versioned marts and the annual draft. The quarterly runner prepares matching-calendar market comparisons for 2027 in a separate section. See the [annual and quarterly runbook](https://github.com/OverLordY/bavaria-energy-analytics/blob/main/docs/RELEASE.md#full-year-2026-refresh).
