with quarter as (
    select date_trunc('hour', start_utc) as start_utc,
        count(*) as n, sum(pv_mwh) as pv_mwh, sum(wind_onshore_mwh) as onshore_mwh,
        sum(wind_offshore_mwh) as offshore_mwh, sum(net_load_mwh) as load_mwh
    from {{ ref('mart_market_quarter') }}
    group by 1
)
select q.start_utc
from quarter q
left join {{ ref('mart_market_hour') }} h on h.start_utc = q.start_utc
where q.n != 4 or h.start_utc is null or q.pv_mwh is distinct from h.pv_mwh
   or q.onshore_mwh is distinct from h.wind_onshore_mwh
   or q.offshore_mwh is distinct from h.wind_offshore_mwh
   or q.load_mwh is distinct from h.net_load_mwh
