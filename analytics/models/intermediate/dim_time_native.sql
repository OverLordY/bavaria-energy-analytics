with bounds as (
    select start_utc, end_utc
    from {{ source('smard_raw', 'smard_window') }}
), intervals as (
    select t.start_utc, t.start_utc + interval '1 hour' as end_utc, 60 as resolution_minutes
    from bounds, lateral range(start_utc, end_utc, interval '1 hour') as t(start_utc)
    union all
    select t.start_utc, t.start_utc + interval '15 minutes', 15
    from bounds, lateral range(
        greatest(start_utc, timestamp '2025-09-30 22:00:00'), end_utc, interval '15 minutes'
    ) as t(start_utc)
), local_clock as (
    select *, timezone('Europe/Berlin', timezone('UTC', start_utc)) as start_local
    from intervals
)
select *,
    start_local::date as market_date,
    date_trunc('month', start_local)::date as market_month,
    extract(year from start_local)::integer as market_year,
    date_diff('minute', start_utc, start_local)::integer as utc_offset_minutes
from local_clock
