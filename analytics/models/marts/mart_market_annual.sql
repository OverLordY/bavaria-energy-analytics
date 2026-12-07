select
    market_zone, power_region, market_year, resolution_minutes,
    min(market_month) as first_month, max(market_month) as last_month,
    count(*) as months_in_window,
    sum(expected_intervals)::bigint as expected_intervals,
    sum(priced_intervals)::bigint as priced_intervals,
    sum(expected_hours) as expected_hours,
    sum(priced_hours) as priced_hours,
    sum(negative_hours) as negative_hours,
    sum(price_time_integral) / nullif(sum(priced_hours), 0) as time_weighted_price_eur_mwh,
    sum(pv_revenue_proxy_eur) / nullif(sum(priced_pv_mwh), 0) as pv_capture_price_eur_mwh,
    sum(pv_mwh) as pv_mwh,
    sum(wind_onshore_mwh) as wind_onshore_mwh,
    sum(wind_offshore_mwh) as wind_offshore_mwh,
    sum(net_load_mwh) as net_load_mwh
from {{ ref('mart_market_monthly') }}
group by market_zone, power_region, market_year, resolution_minutes
