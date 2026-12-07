select
    series,
    region as power_region,
    resolution_minutes,
    start_utc,
    end_utc,
    value as energy_mwh,
    source_file
from {{ source('smard_raw', 'smard_observation') }}
where series in ('pv_actual', 'wind_onshore_actual', 'wind_offshore_actual', 'net_load_actual')
  and unit = 'MWh'
