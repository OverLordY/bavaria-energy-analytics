# Data dictionary

| Table or export | Grain | Main measures and units |
| --- | --- | --- |
| market.fct_market_interval | UTC start × interval resolution | DE–LU day-ahead price in EUR/MWh; German PV, onshore and offshore wind and load in MWh |
| day_ahead_intervals | UTC start × interval resolution, from 2025 | DE–LU day-ahead price in EUR/MWh and price basis; the price explorer displays ct/kWh |
| market.mart_market_monthly | Berlin calendar month × interval resolution | Priced hours, negative hours, price-time integral, PV revenue proxy in EUR, matching PV MWh |
| districts | Kreis AGS (text, five characters) | District label, type and administrative region |
| installed_capacity | Kreis AGS | Installed PV gross MWp, battery net MW, usable battery MWh and register counts |
| capacity_additions | Kreis AGS × commissioning year | PV gross MWp, battery net MW and battery usable MWh added |
| bavaria_pv_redispatch | Published month | Bavaria PV reduction in GWh |
| tso_coverage | Publication month | Requested days, days with recorded starts, published rows and coverage status |
| fct_scenario_interval | PV scenario × UTC hour | PV output, charge/discharge, losses, SOC and export in MWh; revenue and wear in EUR |
| annual_comparison | Year | Annual PV and hybrid operating cash flow, annual battery capital recovery, incremental cash flow in EUR |
| fct_procurement_hour | Strategy × UTC hour | Demand, spot volume, physical block and shifted energy in MWh; costs in EUR |
| period_comparison | Period ID × strategy | Total cost in EUR, demand in MWh, daily cost P95 in EUR, shifted energy MWh, peak import MW |
| ppa_break_even | Supported period | Delivered block price at cost parity with spot or flexible spot, EUR/MWh |

Date keys use Europe/Berlin for market days and periods. Intervals use UTC, including the repeated autumn hour. The hourly and native 15-minute series overlap from October 2025. Negative share divides negative hours by priced hours. Capture price divides the PV revenue proxy by priced PV generation MWh. Cost per MWh divides procurement cost by demand. P95 is the continuous 95th percentile of the daily costs in the selected period. Filter a single period before aggregating overlapping period summaries.

Synthetic PV inputs exercise the same file schema, fallback branch and daily SOC balance. Synthetic shapes exercise the five-digit AGS join. [Source register](../data/sources.yml)
