with mode as (
    select mode from {{ source('smard_raw', 'smard_window') }}
), checks as (
    select 'pilot input contains 27,885 measurements' as assertion
    where (select count(*) from {{ source('smard_raw', 'smard_observation') }}) != 27885
    union all
    select 'September hourly expected 720 intervals and 60 negative hours'
    where not exists (
        select 1 from {{ ref('mart_market_monthly') }}
        where market_month = date '2025-09-01' and resolution_minutes = 60
          and expected_intervals = 720 and negative_hours = 60
    )
    union all
    select 'October hourly expected 745 intervals and 48 negative hours'
    where not exists (
        select 1 from {{ ref('mart_market_monthly') }}
        where market_month = date '2025-10-01' and resolution_minutes = 60
          and expected_intervals = 745 and negative_hours = 48
    )
    union all
    select 'October native expected 2980 intervals and 49.75 negative hours'
    where not exists (
        select 1 from {{ ref('mart_market_monthly') }}
        where market_month = date '2025-10-01' and resolution_minutes = 15
          and expected_intervals = 2980 and negative_hours = 49.75
    )
    union all
    select 'October 26 fall-back expected 25 hours and 100 quarters'
    where (select count(*) from {{ ref('mart_market_hour') }} where market_date = date '2025-10-26') != 25
       or (select count(*) from {{ ref('mart_market_quarter') }} where market_date = date '2025-10-26') != 100
)
select assertion from checks, mode where mode = 'pilot'
