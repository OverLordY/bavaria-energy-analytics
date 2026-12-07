select
    market_zone, power_region, market_year, market_month, resolution_minutes,
    count(*) as expected_intervals,
    count(price_eur_mwh) as priced_intervals,
    count(pv_mwh) as pv_intervals,
    count(wind_onshore_mwh) as wind_onshore_intervals,
    count(wind_offshore_mwh) as wind_offshore_intervals,
    count(net_load_mwh) as load_intervals,
    sum(interval_hours) as expected_hours,
    sum(case when price_eur_mwh is not null then interval_hours else 0 end) as priced_hours,
    sum(case when is_negative_price then interval_hours else 0 end) as negative_hours,
    sum(price_eur_mwh * interval_hours) as price_time_integral,
    sum(price_eur_mwh * pv_mwh) as pv_revenue_proxy_eur,
    sum(pv_mwh) filter (where price_eur_mwh is not null) as priced_pv_mwh,
    sum(pv_mwh) filter (where is_negative_price) as pv_mwh_during_negative_prices,
    sum(pv_mwh) as pv_mwh,
    sum(wind_onshore_mwh) as wind_onshore_mwh,
    sum(wind_offshore_mwh) as wind_offshore_mwh,
    sum(net_load_mwh) as net_load_mwh
from {{ ref('fct_market_interval') }}
group by market_zone, power_region, market_year, market_month, resolution_minutes
