with source_prices as (
    select * from {{ ref('stg_smard_prices') }}
), hourly_from_quarters as (
    select market_zone, date_trunc('hour', start_utc) as start_utc,
        date_trunc('hour', start_utc) + interval '1 hour' as end_utc,
        case when count(*) = 4 and count(price_eur_mwh) = 4
            then round(sum(price_eur_mwh) * 0.25, 2)::decimal(24, 6)
        end as price_eur_mwh
    from source_prices
    where resolution_minutes = 15
    group by market_zone, date_trunc('hour', start_utc)
)
select market_zone, resolution_minutes, start_utc, end_utc, price_eur_mwh,
    case when resolution_minutes = 15 then 'native_15min' else 'smard_hourly' end as price_basis
from source_prices
union all
select q.market_zone, 60, q.start_utc, q.end_utc, q.price_eur_mwh, 'mean_of_4_quarters'
from hourly_from_quarters q
where not exists (
    select 1 from source_prices h
    where h.market_zone = q.market_zone and h.resolution_minutes = 60 and h.start_utc = q.start_utc
)
