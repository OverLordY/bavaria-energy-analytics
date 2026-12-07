CREATE TABLE mart_finance_month AS
WITH monthly AS (
    SELECT scenario, market_year, market_month, count(*) AS hours,
        count(*) FILTER (WHERE pv_model_source = 'ERA5_fill') AS pv_filled_hours,
        sum(pv_potential_mwh) AS pv_potential_mwh,
        sum(inverter_clipping_mwh) AS inverter_clipping_mwh,
        sum(assumed_network_curtailment_mwh) AS assumed_network_curtailment_mwh,
        sum(pv_direct_export_mwh) AS pv_direct_export_mwh,
        sum(pv_battery_charge_mwh) AS pv_battery_charge_mwh,
        sum(pv_charge_without_displacing_sales_mwh) AS pv_charge_without_displacing_sales_mwh,
        sum(pv_charge_displacing_sales_mwh) AS pv_charge_displacing_sales_mwh,
        sum(battery_grid_import_mwh) AS battery_grid_import_mwh,
        sum(battery_discharge_mwh) AS battery_discharge_mwh,
        sum(battery_losses_mwh) AS battery_losses_mwh,
        sum(connection_spill_mwh) AS connection_spill_mwh,
        sum(voluntary_price_curtailment_mwh) AS voluntary_price_curtailment_mwh,
        sum(total_export_mwh) AS total_export_mwh,
        sum(battery_discharge_equivalent_cycles) AS battery_discharge_equivalent_cycles,
        sum(pv_revenue_eur) AS pv_revenue_eur,
        sum(battery_revenue_eur) AS battery_revenue_eur,
        sum(grid_charge_cost_eur) AS grid_charge_cost_eur,
        sum(battery_wear_eur) AS battery_wear_eur
    FROM fct_scenario_interval GROUP BY ALL
), allocated_costs AS (
    SELECT monthly.*, d.year_role,
        s.pv_fixed_opex_eur_year * hours / d.hours_year AS pv_fixed_opex_eur,
        s.battery_fixed_opex_eur_year * hours / d.hours_year AS battery_fixed_opex_eur,
        s.battery_capital_recovery_eur_year * hours / d.hours_year AS battery_capital_recovery_eur
    FROM monthly
    JOIN dim_scenario s USING (scenario)
    JOIN dim_year d USING (market_year)
)
SELECT *,
    pv_revenue_eur + battery_revenue_eur AS gross_revenue_eur,
    pv_revenue_eur + battery_revenue_eur - grid_charge_cost_eur - battery_wear_eur
        - pv_fixed_opex_eur - battery_fixed_opex_eur AS operating_cash_flow_eur
FROM allocated_costs;

CREATE TABLE mart_finance_year AS
SELECT scenario, market_year, year_role,
    sum(hours) AS hours, sum(pv_filled_hours) AS pv_filled_hours,
    sum(pv_potential_mwh) AS pv_potential_mwh,
    sum(total_export_mwh) AS total_export_mwh,
    sum(pv_direct_export_mwh) AS pv_direct_export_mwh,
    sum(pv_battery_charge_mwh) AS pv_battery_charge_mwh,
    sum(pv_charge_without_displacing_sales_mwh) AS pv_charge_without_displacing_sales_mwh,
    sum(pv_charge_displacing_sales_mwh) AS pv_charge_displacing_sales_mwh,
    sum(battery_grid_import_mwh) AS battery_grid_import_mwh,
    sum(battery_discharge_mwh) AS battery_discharge_mwh,
    sum(battery_losses_mwh) AS battery_losses_mwh,
    sum(inverter_clipping_mwh) AS inverter_clipping_mwh,
    sum(assumed_network_curtailment_mwh) AS assumed_network_curtailment_mwh,
    sum(connection_spill_mwh) AS connection_spill_mwh,
    sum(voluntary_price_curtailment_mwh) AS voluntary_price_curtailment_mwh,
    sum(battery_discharge_equivalent_cycles) AS battery_discharge_equivalent_cycles,
    sum(pv_revenue_eur) AS pv_revenue_eur, sum(battery_revenue_eur) AS battery_revenue_eur,
    sum(grid_charge_cost_eur) AS grid_charge_cost_eur, sum(battery_wear_eur) AS battery_wear_eur,
    sum(pv_fixed_opex_eur) AS pv_fixed_opex_eur, sum(battery_fixed_opex_eur) AS battery_fixed_opex_eur,
    sum(battery_capital_recovery_eur) AS battery_capital_recovery_eur,
    sum(gross_revenue_eur) AS gross_revenue_eur, sum(operating_cash_flow_eur) AS operating_cash_flow_eur,
    sum(gross_revenue_eur) / nullif(sum(total_export_mwh), 0) AS export_weighted_price_eur_mwh
FROM mart_finance_month GROUP BY ALL;

CREATE TABLE mart_battery_incremental AS
WITH paired AS (
    SELECT a.market_year, a.year_role, a.hours, a.pv_potential_mwh,
        a.total_export_mwh AS pv_only_export_mwh, b.total_export_mwh AS hybrid_export_mwh,
        b.pv_battery_charge_mwh, b.pv_charge_without_displacing_sales_mwh, b.pv_charge_displacing_sales_mwh,
        b.battery_discharge_mwh, b.battery_losses_mwh, b.battery_discharge_equivalent_cycles,
        a.operating_cash_flow_eur AS pv_only_operating_eur,
        b.operating_cash_flow_eur AS hybrid_operating_eur,
        b.pv_revenue_eur - a.pv_revenue_eur AS delta_direct_pv_revenue_eur,
        b.battery_revenue_eur, b.grid_charge_cost_eur, b.battery_wear_eur, b.battery_fixed_opex_eur,
        b.gross_revenue_eur - a.gross_revenue_eur AS delta_gross_revenue_eur,
        b.operating_cash_flow_eur - a.operating_cash_flow_eur AS delta_operating_eur,
        b.battery_capital_recovery_eur
    FROM mart_finance_year a JOIN mart_finance_year b USING (market_year)
    WHERE a.scenario = 'pv_only' AND b.scenario = 'pv_battery'
)
SELECT *, delta_operating_eur - battery_capital_recovery_eur AS delta_after_capital_recovery_eur
FROM paired;

CREATE TABLE mart_finance_evaluation AS
SELECT count(*) AS years, min(market_year) AS first_year, max(market_year) AS last_year,
    avg(pv_only_operating_eur) AS pv_only_annual_mean_operating_eur,
    avg(hybrid_operating_eur) AS hybrid_annual_mean_operating_eur,
    avg(delta_direct_pv_revenue_eur) AS annual_mean_delta_direct_pv_revenue_eur,
    avg(battery_revenue_eur) AS annual_mean_battery_revenue_eur,
    avg(grid_charge_cost_eur) AS annual_mean_grid_charge_cost_eur,
    avg(battery_wear_eur) AS annual_mean_battery_wear_eur,
    avg(battery_fixed_opex_eur) AS annual_mean_battery_fixed_opex_eur,
    avg(delta_operating_eur) AS annual_mean_delta_operating_eur,
    avg(battery_capital_recovery_eur) AS annual_mean_battery_capital_recovery_eur,
    avg(delta_after_capital_recovery_eur) AS annual_mean_delta_after_capital_recovery_eur
FROM mart_battery_incremental WHERE year_role = 'evaluation';
