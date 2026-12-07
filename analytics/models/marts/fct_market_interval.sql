select
    concat('DE-LU|', t.resolution_minutes, '|', t.start_utc) as market_interval_id,
    t.start_utc, t.end_utc, t.resolution_minutes, t.start_local, t.market_date,
    t.market_month, t.market_year, t.utc_offset_minutes,
    'DE-LU' as market_zone,
    'DE' as power_region,
    p.price_basis, p.price_eur_mwh,
    a.pv_mwh, a.wind_onshore_mwh, a.wind_offshore_mwh, a.net_load_mwh,
    a.net_load_mwh - a.pv_mwh - a.wind_onshore_mwh - a.wind_offshore_mwh as residual_load_mwh,
    t.resolution_minutes / 60.0 as interval_hours,
    (p.price_eur_mwh < 0) as is_negative_price
from {{ ref('dim_time_native') }} t
left join {{ ref('int_smard_prices') }} p
    on p.start_utc = t.start_utc and p.resolution_minutes = t.resolution_minutes and p.market_zone = 'DE-LU'
left join {{ ref('int_smard_power') }} a
    on a.start_utc = t.start_utc and a.resolution_minutes = t.resolution_minutes and a.power_region = 'DE'
