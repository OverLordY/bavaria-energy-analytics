"""Build comparable hourly price-driver summaries for local and demo inputs."""

from export_bi_marts import export
from run_smard import fetch_records

PROXIES = """
    SELECT *, 'German PV' AS solar_proxy, pv_gw AS sun FROM driver_hours
    UNION ALL
    SELECT *, 'Forchheim irradiance' AS solar_proxy, ghi_wm2 AS sun FROM driver_hours
"""
THRESHOLDS = """
    SELECT solar_proxy, quantile_cont(sun, 0.75) AS sun_p75,
           quantile_cont(wind_gw, 0.75) AS wind_p75, quantile_cont(demand_gw, 0.25) AS demand_p25
    FROM eligible GROUP BY solar_proxy
"""
GROUPS = """
    WITH periods AS (
        SELECT *, 'All hours' AS clock_window FROM eligible
        UNION ALL
        SELECT *, '12:00–18:00' AS clock_window FROM eligible WHERE delivery_hour BETWEEN 12 AND 17
    ), classified AS (
        SELECT p.solar_proxy, clock_window, delivery_year,
               sun >= sun_p75 AS high_sun, wind_gw >= wind_p75 AS high_wind,
               demand_gw <= demand_p25 AS low_demand, price_eur_mwh < 0 AS negative
        FROM periods p JOIN cutoffs USING (solar_proxy)
    ), counted AS (
        SELECT solar_proxy, clock_window, delivery_year, high_sun, high_wind, low_demand,
               count(*) AS hours, count_if(negative)::BIGINT AS negative_hours
        FROM classified GROUP BY ALL
    ), flags(flag) AS (VALUES (true), (false)), combinations AS (
        SELECT solar_proxy, clock_window, delivery_year, a.flag AS high_sun,
               b.flag AS high_wind, c.flag AS low_demand
        FROM cutoffs CROSS JOIN (SELECT DISTINCT clock_window, delivery_year FROM periods)
        CROSS JOIN flags a CROSS JOIN flags b CROSS JOIN flags c
    )
    SELECT k.*, coalesce(hours, 0) AS hours, coalesce(negative_hours, 0) AS negative_hours,
           100.0 * negative_hours / nullif(hours, 0) AS negative_share_pct
    FROM combinations k LEFT JOIN counted USING (solar_proxy, clock_window, delivery_year,
                                                  high_sun, high_wind, low_demand)
    ORDER BY solar_proxy, clock_window, delivery_year, high_sun DESC, high_wind DESC, low_demand DESC
"""


def verification(db):
    summary = fetch_records(db, """
        SELECT delivery_year, count(*) AS expected_hours, count(DISTINCT start_utc) AS distinct_hours,
               count(price_eur_mwh) AS price_hours, count(pv_gw) AS pv_hours,
               count(wind_onshore_gw) AS wind_onshore_hours, count(wind_offshore_gw) AS wind_offshore_hours,
               count(demand_gw) AS demand_hours, count(ghi_wm2) AS ghi_hours,
               count(*) FILTER (WHERE price_eur_mwh < 0) AS negative_hours
        FROM driver_hours GROUP BY delivery_year ORDER BY delivery_year
    """)
    fields = ("distinct_hours", "price_hours", "pv_hours", "wind_onshore_hours",
              "wind_offshore_hours", "demand_hours", "ghi_hours")
    if len(summary) != 2 or any(row[field] != row["expected_hours"] for row in summary for field in fields):
        raise ValueError(f"Incomplete common hourly inputs: {summary}")
    if db.execute("""
        SELECT count(*) FROM driver_hours
        WHERE least(pv_gw, wind_onshore_gw, wind_offshore_gw, demand_gw, ghi_wm2) < 0
    """).fetchone()[0]:
        raise ValueError("A SMARD generation, demand or irradiance value is negative")
    return summary


def export_driver_marts(db, output):
    summary = verification(db)
    db.execute(f"""
        CREATE TEMP VIEW eligible AS
        SELECT * FROM ({PROXIES})
        WHERE sun IS NOT NULL AND wind_gw IS NOT NULL AND demand_gw IS NOT NULL AND price_eur_mwh IS NOT NULL
    """)
    db.execute(f"CREATE TEMP VIEW cutoffs AS {THRESHOLDS}")
    cutoffs = fetch_records(db, "SELECT * FROM cutoffs ORDER BY solar_proxy")
    export(db, "price_driver_hours", "SELECT * FROM driver_hours ORDER BY start_utc", output)
    export(db, "price_driver_groups", GROUPS, output)
    return summary, cutoffs
