with quarter as (
    select power_region, start_utc, series, energy_mwh
    from {{ ref('stg_smard_power') }}
    where resolution_minutes = 15
), compatible_grains as (
    select power_region, start_utc, series, 15 as resolution_minutes, energy_mwh
    from quarter
    union all
    select power_region, date_trunc('hour', start_utc), series, 60,
        case when count(*) = 4 and count(energy_mwh) = 4 then sum(energy_mwh) end
    from quarter
    group by power_region, date_trunc('hour', start_utc), series
)
select
    power_region, start_utc, resolution_minutes,
    max(energy_mwh) filter (where series = 'pv_actual') as pv_mwh,
    max(energy_mwh) filter (where series = 'wind_onshore_actual') as wind_onshore_mwh,
    max(energy_mwh) filter (where series = 'wind_offshore_actual') as wind_offshore_mwh,
    max(energy_mwh) filter (where series = 'net_load_actual') as net_load_mwh
from compatible_grains
group by power_region, start_utc, resolution_minutes
