with observations as (
    select * from {{ source('smard_raw', 'smard_observation') }}
), invalid as (
    select series, observations.start_utc, resolution_minutes
    from observations cross join {{ source('smard_raw', 'smard_window') }} w
    where observations.start_utc < w.start_utc or observations.start_utc >= w.end_utc
       or date_diff('minute', observations.start_utc, observations.end_utc) != resolution_minutes
       or extract(second from observations.start_utc) != 0
       or extract(minute from observations.start_utc) % resolution_minutes != 0
       or not (
         (series = 'day_ahead' and region = 'DE-LU' and unit = 'EUR/MWh'
           and (resolution_minutes = 60 or
              (resolution_minutes = 15 and observations.start_utc >= timestamp '2025-09-30 22:00:00')))
         or (series in ('pv_actual', 'wind_onshore_actual', 'wind_offshore_actual', 'net_load_actual')
           and region = 'DE' and unit = 'MWh' and resolution_minutes = 15)
       )
)
select * from invalid
union all
select series, start_utc, resolution_minutes
from observations
group by series, region, start_utc, resolution_minutes
having count(*) != 1
