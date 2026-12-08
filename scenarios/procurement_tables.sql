CREATE TABLE mart_procurement_day AS
SELECT scenario, market_date, market_year, min(market_month) AS market_month,
    min(year_role) AS year_role, count(*) AS hours,
    sum(demand_mwh) AS demand_mwh, sum(ppa_mwh) AS ppa_mwh, sum(spot_mwh) AS spot_mwh,
    sum(shift_in_mwh) AS shifted_mwh, max(demand_mwh) AS peak_import_mw,
    sum(spot_cost_eur) AS spot_cost_eur, sum(ppa_cost_eur) AS ppa_cost_eur,
    sum(wholesale_cost_eur) AS wholesale_cost_eur,
    sum(flex_cost_eur) AS flex_cost_eur, sum(comparison_cost_eur) AS comparison_cost_eur
FROM fct_procurement_hour GROUP BY scenario, market_date, market_year;

CREATE TABLE dim_procurement_period_year AS
WITH years AS (SELECT DISTINCT market_year, year_role FROM fct_procurement_hour),
bounds AS (SELECT min(market_year) AS first_year, max(market_year) AS last_year FROM years)
SELECT market_year, market_year::VARCHAR AS period_id, year_role AS period_role FROM years
UNION ALL
SELECT market_year, '2024–2025', 'evaluation_combined' FROM years WHERE year_role='evaluation'
UNION ALL
SELECT market_year, '2025–2026', 'latest_comparison' FROM years, bounds
WHERE last_year=2026 AND market_year >= 2025
UNION ALL
SELECT market_year, concat(first_year, '–', last_year), 'history_all' FROM years, bounds;

CREATE TABLE mart_procurement_summary AS
WITH period_days AS (
    SELECT p.period_id, p.period_role, d.* EXCLUDE (year_role)
    FROM mart_procurement_day d JOIN dim_procurement_period_year p USING (market_year)
), paired AS (
    SELECT *, comparison_cost_eur-
        max(comparison_cost_eur) FILTER (WHERE scenario='spot')
        OVER (PARTITION BY period_id, market_date) AS delta_to_spot_eur
    FROM period_days
)
SELECT period_id, period_role, scenario, count(*) AS days, sum(hours) AS hours,
    sum(demand_mwh) AS demand_mwh, sum(ppa_mwh) AS ppa_mwh, sum(spot_mwh) AS spot_mwh,
    sum(ppa_mwh)/sum(demand_mwh) AS hedged_mwh_share,
    sum(spot_cost_eur) AS spot_cost_eur, sum(ppa_cost_eur) AS ppa_cost_eur,
    sum(wholesale_cost_eur) AS wholesale_cost_eur, sum(flex_cost_eur) AS flex_cost_eur,
    sum(comparison_cost_eur) AS comparison_cost_eur, sum(delta_to_spot_eur) AS delta_to_spot_eur,
    sum(wholesale_cost_eur)/sum(demand_mwh) AS wholesale_eur_mwh,
    sum(comparison_cost_eur)/sum(demand_mwh) AS comparison_eur_mwh,
    quantile_cont(wholesale_cost_eur, 0.95) AS p95_daily_wholesale_eur,
    quantile_cont(comparison_cost_eur, 0.95) AS p95_daily_comparison_eur,
    max(comparison_cost_eur) AS max_daily_comparison_eur,
    max(peak_import_mw) AS peak_import_mw, sum(shifted_mwh) AS shifted_mwh,
    count(*) FILTER (WHERE shifted_mwh > 0) AS shifted_days
FROM paired GROUP BY period_id, period_role, scenario;

CREATE TABLE mart_procurement_month AS
SELECT scenario, market_year, market_month, year_role,
    count(*) AS days, sum(hours) AS hours, sum(demand_mwh) AS demand_mwh,
    sum(ppa_mwh) AS ppa_mwh, sum(spot_mwh) AS spot_mwh, sum(shifted_mwh) AS shifted_mwh,
    max(peak_import_mw) AS peak_import_mw,
    sum(wholesale_cost_eur) AS wholesale_cost_eur, sum(flex_cost_eur) AS flex_cost_eur,
    sum(comparison_cost_eur) AS comparison_cost_eur,
    sum(comparison_cost_eur)/sum(demand_mwh) AS comparison_eur_mwh,
    quantile_cont(comparison_cost_eur, 0.95) AS p95_daily_comparison_eur
FROM mart_procurement_day GROUP BY scenario, market_year, market_month, year_role;

CREATE TABLE mart_procurement_ppa_threshold AS
WITH interval_blocks AS (
    SELECT p.period_id, h.price_eur_mwh, h.ppa_mwh
    FROM fct_procurement_hour h JOIN dim_procurement_period_year p USING (market_year)
    WHERE h.scenario='ppa' AND p.period_role<>'history_all'
)
, thresholds AS (
    SELECT period_id, sum(ppa_mwh) AS block_mwh,
        sum(price_eur_mwh*ppa_mwh)/sum(ppa_mwh) AS ppa_breakeven_vs_spot_eur_mwh
    FROM interval_blocks GROUP BY period_id
)
SELECT thresholds.*, ppa_breakeven_vs_spot_eur_mwh + f.delta_to_spot_eur/block_mwh
    AS ppa_breakeven_vs_spot_flex_eur_mwh
FROM thresholds JOIN mart_procurement_summary f USING (period_id)
WHERE f.scenario='spot_flex';

CREATE TABLE mart_procurement_expensive_day AS
WITH same_date AS (
    SELECT market_date, max(demand_mwh) AS demand_mwh,
        max(comparison_cost_eur) FILTER (WHERE scenario='spot') AS spot_eur,
        max(comparison_cost_eur) FILTER (WHERE scenario='ppa') AS ppa_eur,
        max(comparison_cost_eur) FILTER (WHERE scenario='spot_flex') AS spot_flex_eur,
        max(shifted_mwh) AS shifted_mwh
    FROM mart_procurement_day WHERE year_role='evaluation' GROUP BY market_date
), ranked AS (
    SELECT *, row_number() OVER (ORDER BY spot_eur DESC, market_date) AS spot_cost_rank,
        ceil(0.05 * count(*) OVER ()) AS top_5_percent_count
    FROM same_date
)
SELECT * FROM ranked WHERE spot_cost_rank <= top_5_percent_count;
