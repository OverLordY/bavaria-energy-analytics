select
    region as market_zone,
    resolution_minutes,
    start_utc,
    end_utc,
    value as price_eur_mwh,
    source_file
from {{ source('smard_raw', 'smard_observation') }}
where series = 'day_ahead' and unit = 'EUR/MWh'
