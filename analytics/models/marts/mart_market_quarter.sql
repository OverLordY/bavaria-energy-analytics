select * from {{ ref('fct_market_interval') }} where resolution_minutes = 15
