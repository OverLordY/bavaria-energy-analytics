# Release v1.0

## Public checkout and verification

The portfolio release is designed to build without provider credentials or historical downloads. The Python 3.12 environment includes a uv lock for dbt, DuckDB and the optional demo dependencies. GitHub Actions has a Windows and Ubuntu fixture job. The local fixture build generates market and solar inputs, synthetic district and publication tables, both scenarios, and the CSV and Parquet contracts consumed by both front ends.

Synthetic coverage mirrors the production model's shape. The check expects 35,064 hourly intervals, 8,836 native quarter-hours, 25 hourly and 100 quarter-hour intervals on 26 October 2025, 96 map keys, and equal daily demand in all procurement strategies. It exercises six Streamlit sections and verifies manifest hashes. The fixture market and financial results use generated prices. The Project findings section reads the versioned findings and methods Markdown shared with GitHub.

**Day & week prices** uses synthetic hourly prices for 2025 and 2026, with 15-minute values from 1 October 2025. **Price drivers** pairs those hours with PV, wind and grid load from the synthetic year-close warehouse, plus the synthetic Forchheim irradiance from Solar overlap. The Cloud exporter accepts the year-close BI folder as --price-bi and its history/smard.duckdb as --driver-market. CI regenerates the bundle and checks the comparison views, hourly values and repeated autumn hour.

## Historical project

The local historical workflow preserves the downloaded source files, exact source manifests and generated marts in the Git-ignored data/local tree. Use the publishers in the [source register](../data/sources.yml) for new input files.

1. Run uv sync --locked. Run uv run --locked python ingestion/run_smard.py history --from-year 2022 --through-year 2025 to rebuild the market DuckDB and run dbt tests.
2. Run the MaStR and BKG ingestion scripts against approved local extracts. Feed the resulting provenanced geographic and Redispatch databases into ingestion/export_bi_marts.py. Run each script with --help for the input paths. The detailed plant crosswalk is local.
3. Download both PVGIS profiles with scenarios/download_pvgis.py, once for SARAH-3 and once for ERA5. Run scenarios/run_bankability.py with the market database, both PV input series and the tracked assumptions. Run scenarios/run_procurement.py with the same market database and the resulting bankability database to enforce exact hourly price alignment.
4. Point Streamlit to the data root containing the versioned marts. Point the historical PBIP to its BI CSV export and use its corresponding historical TopoJSON. After import, use streamlit_app/parity.dax and the verifier to reconcile the historical results.

Completed historical market years are 2022–2025. MaStR is a 2 December 2026 register snapshot. The official Bavaria Redispatch series reaches July 2026 in this release. Netztransparenz coverage includes a preliminary December window through 2 December. The scenario calibration year is 2023, 2022 is a retrospective stress comparison and 2024–2025 are the held-out evaluation years.

The repository uses no declared open-source license for the original code. Provider terms and attribution are recorded separately. Publication is a repository-owner action.

## Full-year 2026 refresh

The historical headline compares **2026 with 2025**. The wider market baseline covers 2022–2026. Scenario calibration stays in 2023, 2024–2025 remains the original evaluation, and 2026 is a separate holdout under the same technical and economic assumptions. The two-year comparison also reports costs across 2025–2026.

After 2026 closes in Europe/Berlin, use a new local output directory and choose the release date. These examples use 15 January 2027 as the release ID. Run from the project root after installing the locked dependencies with the demo extra.

~~~powershell
$release = '2027-01-15'
$annual = "data/local/year-close/$release"
uv run --locked --extra demo python scripts/update_year_close.py build --release $release --output $annual
.\streamlit_app\run.ps1 -DataRoot $annual -Release $release
~~~

The build reuses verified market and PVGIS archives from the existing local project when available. It downloads the remaining SMARD and PVGIS inputs, builds dbt models, validates interval coverage and runs both scenarios against the same hourly prices. A successful build writes a new set of marts, a manifest and **findings_2025_2026.md**. Downloads are cached in the adjacent directory ending in **-inputs** so a retry can reuse them. Use a new release ID and output directory for a revision.

JRC PVGIS must provide the full 2026 site profile in the supported hourly format. If the provider has yet to publish it, the market downloads can already be reused from the input cache. Resume once both SARAH-3 and ERA5 are available, or pass **--pvgis** pointing to an existing verified JRC archive containing both series and their source sidecars for 2022–2026. The historical build rejects synthetic profiles and incomplete coverage. [JRC PVGIS release notes](https://photovoltaic-geographic-information-system.ec.europa.eu/api/release-notes)

The capacity map and Redispatch are independently dated. The command can reuse the December 2026 snapshots or take reviewed replacements via **--geo-dir** and **--redispatch-dir**. For full-year Redispatch, run the downloader with **--start-year 2024 --as-of 2026-12-31 --output <raw-folder>** and run the Redispatch builder with the updated SMARD chart CSV, verified geographic bridge, plant register and the same cutoff. Use **--help** for the local paths. For a newer MaStR snapshot, run the archive normalization and geographic build with that archive’s actual date. If SMARD regional data lag, the draft compares the same contiguous months in the two years and preserves the published cutoff. [Redispatch downloader](../ingestion/download_redispatch.py) · [Redispatch builder](../ingestion/build_redispatch.py) · [MaStR/BKG builder](../ingestion/build_bavaria_geo.py)

After reviewing the draft and checking published SMARD annual figures when available, apply the annual section to the shared findings in a Git checkout. The command validates the release and its hashes. Review the diff and commit the Markdown to the GitHub branch deployed by Streamlit.

~~~powershell
uv run --locked --extra demo python scripts/update_year_close.py apply-findings --release-root $annual
git diff -- docs/PROJECT_FINDINGS.md
~~~

The public findings are aggregate results and scenario outputs. The interactive Community Cloud tabs use the bundled synthetic fixture. Run the new historical marts locally using the explicit data root and release ID.

## Quarterly market updates in 2027

The quarterly script downloads one closed quarter of SMARD data and compares it with the same quarter from the verified 2026 annual release. It reports hourly and native 15-minute metrics separately. Each quarter has its own output, checksum and entry in the shared findings. The annual 2025–2026 scenario comparison remains the benchmark. Source-lagged Redispatch and MaStR can be refreshed separately with their own dates.

~~~powershell
$quarter = 'data/local/quarterly/2027-Q1'
uv run --locked --extra demo python scripts/update_quarter.py build --quarter 1 --baseline $annual --output $quarter
uv run --locked --extra demo python scripts/update_quarter.py apply-findings --quarter-root $quarter
git diff -- docs/PROJECT_FINDINGS.md
~~~

Use quarter 2, 3 or 4 after the corresponding calendar quarter closes. Use a new output directory for a revised pull. Applying a revised quarter refreshes its existing section in Streamlit and GitHub. All publication steps use the same findings document and normal Git review.

### Offline rehearsal

~~~powershell
uv run --locked --extra demo python scripts/update_year_close.py build --synthetic --release 2027-01-15 --output data/local/year-close-fixture
uv run --locked --extra demo python scripts/update_quarter.py build --synthetic --quarter 1 --baseline data/local/year-close-fixture --output data/local/quarterly-fixture
~~~

These commands generate complete test windows without external data downloads. Both publication commands reject synthetic drafts.
