-- Build geographic facts and additive marts from MaStR/BKG.
CREATE TABLE geo_units AS
WITH typed AS (
    SELECT u.*, g.kreis_ags AS bkg_kreis_ags,
        trim(u.gemeinde_ags) AS source_ags,
        try_cast(u.commissioned_on AS DATE) AS commissioning_date,
        try_cast(u.retired_on AS DATE) AS retirement_date,
        try_cast(u.net_kw AS DECIMAL(20, 6)) AS source_net_kw,
        try_cast(u.gross_kw AS DECIMAL(20, 6)) AS source_gross_kw
    FROM geo_units_input u LEFT JOIN geo_gemeinde g
        ON trim(u.gemeinde_ags) = g.gemeinde_ags
)
SELECT unit_id, state_code, country_code, source_ags AS gemeinde_ags,
    CASE WHEN operating_status = '35' THEN true ELSE false END AS in_operation,
    operating_status, system_status, commissioned_on AS raw_commissioned_on,
    commissioning_date, retirement_date, registry_district,
    CASE WHEN source_net_kw > 0 THEN source_net_kw END AS net_kw,
    CASE WHEN source_gross_kw > 0 THEN source_gross_kw END AS gross_kw,
    CASE WHEN technology = 'pv' THEN 'pv'
         WHEN storage_type = '524' THEN 'battery'
         ELSE 'other_storage' END AS technology,
    storage_asset_id, storage_type,
    CASE
        WHEN coalesce(state_code, '1403') <> '1403' OR coalesce(country_code, '84') <> '84'
            THEN 'conflicting_state_or_country'
        WHEN source_ags IS NULL THEN 'missing_ags'
        WHEN NOT regexp_full_match(source_ags, '[0-9]{8}') THEN 'invalid_ags'
        WHEN bkg_kreis_ags IS NULL THEN 'not_in_bkg_bavaria'
        ELSE 'matched'
    END AS mapping_status,
    CASE WHEN coalesce(state_code, '1403') = '1403'
              AND coalesce(country_code, '84') = '84'
         THEN bkg_kreis_ags END AS kreis_ags
FROM typed;

CREATE TABLE geo_battery_assets AS
SELECT storage_asset_id, asset_status,
    CASE WHEN capacity_kwh > 0 THEN capacity_kwh END AS usable_kwh
FROM (
    SELECT storage_asset_id, asset_status, try_cast(usable_kwh AS DECIMAL(20, 6)) AS capacity_kwh
    FROM geo_storage_input
    SEMI JOIN (SELECT DISTINCT storage_asset_id FROM geo_units WHERE technology = 'battery')
        USING (storage_asset_id)
);

CREATE VIEW geo_eligible_unit_periods AS
SELECT 'stock' AS period, 0 AS unit_year, u.*
FROM geo_units u WHERE in_operation AND technology IN ('pv', 'battery')
UNION ALL
SELECT 'additions' AS period, year(commissioning_date) AS unit_year, u.*
FROM geo_units u CROSS JOIN geo_parameters p
WHERE u.technology IN ('pv', 'battery') AND operating_status IN ('35', '37', '38')
  AND commissioning_date BETWEEN DATE '2022-01-01' AND least(p.as_of, DATE '2026-12-31');

-- Energy is assigned once per physical storage asset, on the earliest valid
-- commissioning date represented by a linked battery unit. For stock only
-- currently operating assets count. Ambiguous or unresolved locations are retained in QA.
CREATE VIEW geo_asset_locations AS
WITH candidates AS (
    SELECT 'stock' AS period, u.* FROM geo_units u
    WHERE technology = 'battery' AND in_operation
    UNION ALL
    SELECT 'additions' AS period, u.* FROM geo_units u CROSS JOIN geo_parameters p
    WHERE technology = 'battery' AND operating_status IN ('35', '37', '38')
      AND commissioning_date <= p.as_of
),
locations AS (
    SELECT period, storage_asset_id, count(*) AS linked_units,
        count(DISTINCT kreis_ags) AS district_count,
        count(*) FILTER (WHERE kreis_ags IS NULL) AS units_without_district,
        min(kreis_ags) AS matched_district, min(commissioning_date) AS first_commissioning_date
    FROM candidates WHERE storage_asset_id IS NOT NULL GROUP BY ALL
)
SELECT loc.*, a.usable_kwh, a.asset_status,
    CASE WHEN loc.period = 'stock' THEN 0 ELSE year(loc.first_commissioning_date) END AS asset_year,
    CASE
        WHEN units_without_district > 0 THEN 'unresolved_unit_geography'
        WHEN district_count <> 1 THEN 'multiple_districts'
        WHEN a.storage_asset_id IS NULL THEN 'asset_not_found'
        WHEN loc.period = 'stock' AND a.asset_status IS DISTINCT FROM '35' THEN 'asset_not_operating'
        WHEN a.usable_kwh IS NULL THEN 'capacity_missing_or_nonpositive'
        ELSE 'included'
    END AS energy_status
FROM locations loc LEFT JOIN geo_battery_assets a USING (storage_asset_id);

CREATE VIEW geo_unit_rollup AS
SELECT period, unit_year, kreis_ags,
    count(*) FILTER (WHERE technology = 'pv') AS pv_units,
    count(net_kw) FILTER (WHERE technology = 'pv') AS pv_net_units_reported,
    count(gross_kw) FILTER (WHERE technology = 'pv') AS pv_gross_units_reported,
    count(*) FILTER (WHERE technology = 'battery') AS battery_units,
    count(net_kw) FILTER (WHERE technology = 'battery') AS battery_net_units_reported,
    sum(net_kw) FILTER (WHERE technology = 'pv') AS pv_net_kw,
    sum(gross_kw) FILTER (WHERE technology = 'pv') AS pv_gross_kw,
    sum(net_kw) FILTER (WHERE technology = 'battery') AS battery_net_kw,
    count(*) FILTER (WHERE technology = 'battery' AND storage_asset_id IS NULL) AS battery_units_without_asset_id
FROM geo_eligible_unit_periods WHERE kreis_ags IS NOT NULL GROUP BY ALL;

CREATE VIEW geo_energy_rollup AS
SELECT period, asset_year, matched_district AS kreis_ags,
    count(*) FILTER (WHERE energy_status = 'included') AS battery_assets_with_usable_energy,
    count(*) FILTER (WHERE energy_status <> 'included') AS battery_assets_without_usable_energy,
    sum(usable_kwh) FILTER (WHERE energy_status = 'included') AS battery_usable_kwh
FROM geo_asset_locations
WHERE district_count = 1 AND units_without_district = 0 GROUP BY ALL;

CREATE VIEW geo_kreis_period AS
WITH periods AS (
    SELECT 'stock' AS period, 0 AS data_year
    UNION ALL SELECT 'additions', range FROM range(2022, 2027)
)
SELECT k.*, p.period, p.data_year, s.as_of AS mastr_as_of, s.boundary_as_of AS bkg_boundary_as_of,
    p.data_year > 0 AND make_date(p.data_year, 12, 31) > s.as_of AS is_year_incomplete,
    coalesce(u.pv_units, 0) AS pv_units,
    coalesce(u.pv_net_units_reported, 0) AS pv_net_units_reported,
    coalesce(u.pv_gross_units_reported, 0) AS pv_gross_units_reported,
    coalesce(u.battery_units, 0) AS battery_units,
    coalesce(u.battery_net_units_reported, 0) AS battery_net_units_reported,
    coalesce(u.battery_units_without_asset_id, 0) AS battery_units_without_asset_id,
    coalesce(e.battery_assets_with_usable_energy, 0) AS battery_assets_with_usable_energy,
    coalesce(e.battery_assets_without_usable_energy, 0) AS battery_assets_without_usable_energy,
    CASE WHEN coalesce(u.pv_units, 0) = 0 THEN 0 ELSE cast(u.pv_net_kw / 1000 AS DECIMAL(24, 9)) END AS pv_net_mw,
    CASE WHEN coalesce(u.pv_units, 0) = 0 THEN 0 ELSE cast(u.pv_gross_kw / 1000 AS DECIMAL(24, 9)) END AS pv_gross_mwp,
    CASE WHEN coalesce(u.battery_units, 0) = 0 THEN 0 ELSE cast(u.battery_net_kw / 1000 AS DECIMAL(24, 9)) END AS battery_net_mw,
    CASE WHEN e.battery_usable_kwh IS NOT NULL THEN cast(e.battery_usable_kwh / 1000 AS DECIMAL(24, 9))
         WHEN coalesce(u.battery_units, 0) = 0 AND e.battery_assets_without_usable_energy IS NULL THEN 0 END AS battery_usable_mwh
FROM geo_kreis k CROSS JOIN periods p CROSS JOIN geo_parameters s
LEFT JOIN geo_unit_rollup u ON (u.kreis_ags, u.period, u.unit_year) = (k.kreis_ags, p.period, p.data_year)
LEFT JOIN geo_energy_rollup e ON (e.kreis_ags, e.period, e.asset_year) = (k.kreis_ags, p.period, p.data_year);

CREATE TABLE mart_kreis_capacity AS
SELECT * EXCLUDE (period, data_year, is_year_incomplete) FROM geo_kreis_period WHERE period = 'stock';

CREATE TABLE mart_kreis_additions AS
SELECT * EXCLUDE (period) FROM geo_kreis_period WHERE period = 'additions';

CREATE VIEW geo_capacity_rollup AS
SELECT coalesce(regierungsbezirk_ags, '09') AS area_ags,
    coalesce(regierungsbezirk_name, 'Bayern') AS area_name,
    count(*) AS districts, mastr_as_of, bkg_boundary_as_of,
    sum(pv_units) AS pv_units, sum(pv_net_units_reported) AS pv_net_units_reported,
    sum(pv_gross_units_reported) AS pv_gross_units_reported, sum(battery_units) AS battery_units,
    sum(battery_net_units_reported) AS battery_net_units_reported,
    sum(battery_assets_with_usable_energy) AS battery_assets_with_usable_energy,
    sum(battery_assets_without_usable_energy) AS battery_assets_without_usable_energy,
    sum(battery_units_without_asset_id) AS battery_units_without_asset_id,
    sum(pv_net_mw) AS pv_net_mw, sum(pv_gross_mwp) AS pv_gross_mwp,
    sum(battery_net_mw) AS battery_net_mw, sum(battery_usable_mwh) AS battery_usable_mwh
FROM mart_kreis_capacity
GROUP BY GROUPING SETS (
    (regierungsbezirk_ags, regierungsbezirk_name, mastr_as_of, bkg_boundary_as_of),
    (mastr_as_of, bkg_boundary_as_of)
);

CREATE TABLE qa_mastr_mapping AS
SELECT technology, in_operation, mapping_status,
    CASE WHEN mapping_status <> 'matched' THEN gemeinde_ags END AS unmatched_ags,
    count(*) AS units, count(net_kw) AS units_with_net_kw,
    cast(sum(net_kw) / 1000 AS DECIMAL(24, 9)) AS net_mw,
    cast(sum(gross_kw) / 1000 AS DECIMAL(24, 9)) AS gross_mw
FROM geo_units GROUP BY ALL;

CREATE TABLE qa_battery_asset_energy AS
SELECT period, asset_year, energy_status, count(*) AS assets, sum(linked_units) AS linked_units,
    count(*) FILTER (WHERE linked_units > 1) AS assets_with_multiple_units,
    count(usable_kwh) AS assets_with_usable_kwh,
    cast(sum(usable_kwh) / 1000 AS DECIMAL(24, 9)) AS reported_mwh
FROM geo_asset_locations GROUP BY ALL;
