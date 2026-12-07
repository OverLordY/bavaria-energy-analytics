select *
from {{ ref('mart_market_monthly') }}
where priced_intervals != expected_intervals
   or pv_intervals != expected_intervals
   or wind_onshore_intervals != expected_intervals
   or wind_offshore_intervals != expected_intervals
   or load_intervals != expected_intervals
