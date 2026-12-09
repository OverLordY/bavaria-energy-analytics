# Release v1.0

## Public checkout and verification

The portfolio release is designed to build without provider credentials or historical downloads. The Python 3.12 environment includes a uv lock for dbt, DuckDB and the optional demo dependencies. GitHub Actions has a Windows and Ubuntu fixture job. The local fixture build generates market and solar inputs, synthetic district and publication tables, both scenarios, and the CSV and Parquet contracts consumed by both front ends.

Synthetic coverage mirrors the production model's shape. The check expects 35,064 hourly intervals, 8,836 native quarter-hours, 25 hourly and 100 quarter-hour intervals on 26 October 2025, 96 map keys, and equal daily demand in all procurement strategies. It exercises five Streamlit sections and verifies manifest hashes. The fixture market and financial results use generated prices. The Project findings section reads the versioned findings and methods Markdown shared with GitHub.

## Historical project

The local historical workflow preserves the downloaded source files, exact source manifests and generated marts in the Git-ignored data/local tree. Use the publishers in the [source register](../data/sources.yml) for new input files.

1. Run uv sync --locked. Run uv run --locked python ingestion/run_smard.py history --from-year 2022 --through-year 2025 to rebuild the market DuckDB and run dbt tests.
2. Run the MaStR and BKG ingestion scripts against approved local extracts. Feed the resulting provenanced geographic and Redispatch databases into ingestion/export_bi_marts.py. Run each script with --help for the input paths. The detailed plant crosswalk is local.
3. Download both PVGIS profiles with scenarios/download_pvgis.py, once for SARAH-3 and once for ERA5. Run scenarios/run_bankability.py with the market database, both PV input series and the tracked assumptions. Run scenarios/run_procurement.py with the same market database and the resulting bankability database to enforce exact hourly price alignment.
4. Point Streamlit to the data root containing the versioned marts. Point the historical PBIP to its BI CSV export and use its corresponding historical TopoJSON. After import, use streamlit_app/parity.dax and the verifier to reconcile the historical results.

Completed historical market years are 2022–2025. MaStR is a 2 December 2026 register snapshot. The official Bavaria Redispatch series reaches July 2026 in this release. Netztransparenz coverage includes a preliminary December window through 2 December. The scenario calibration year is 2023, 2022 is a retrospective stress comparison and 2024–2025 are the held-out evaluation years.

The repository uses no declared open-source license for the original code. Provider terms and attribution are recorded separately. Publication is a repository-owner action.

## Full-year 2026 refresh

[Ukrainian runbook and scheduled annual command](YEAR_CLOSE_2026_UK.md#автоматичне-річне-оновлення)

Run `uv run --locked --extra demo python -X utf8 scripts/run_year_close_2026.py` from the project root after the calendar closes in Europe/Berlin. The command creates a quarterly baseline once the market and Forchheim data pass coverage checks. It reuses that verified market and weather in the full annual release when the remaining scenario data are ready. Each release includes a separate review draft. The Windows and Ubuntu CI matrix builds both synthetic release scopes and runs all four quarter comparisons using the standalone baseline.

The historical headline compares **2026 with 2025**. The wider market baseline covers 2022–2026. Scenario calibration stays in 2023, 2024–2025 remains the original evaluation, and 2026 is a separate holdout under the same technical and economic assumptions. The two-year comparison also reports costs across 2025–2026.

After 2026 closes in Europe/Berlin, use a new local output directory and choose the release date. These examples use 15 January 2027 as the release ID. Run from the project root after installing the locked dependencies with the demo extra.

~~~powershell
$release = '2027-01-15'
$annual = "data/local/year-close/$release"
uv run --locked --extra demo python scripts/update_year_close.py build --release $release --output $annual
.\streamlit_app\run.ps1 -DataRoot $annual -Release $release
~~~

The build reuses verified market and PVGIS archives from the existing local project when available. It downloads the remaining SMARD and PVGIS inputs, builds dbt models, validates interval coverage and runs both scenarios against the same hourly prices. The same run builds the Forchheim weather and Price drivers marts for 2025–2026 from the annual release. A successful build writes a new set of marts, a manifest and **findings_2025_2026.md**. Downloads are cached in the adjacent directory ending in **-inputs** so a retry can reuse them. Use a new release ID and output directory for a revision.

JRC PVGIS must provide the full 2026 site profile in the supported hourly format. If the provider has yet to publish it, the market downloads can already be reused from the input cache. Resume once both SARAH-3 and ERA5 are available, or pass **--pvgis** pointing to an existing verified JRC archive containing both series and their source sidecars for 2022–2026. The historical build rejects synthetic profiles and incomplete coverage. [JRC PVGIS release notes](https://photovoltaic-geographic-information-system.ec.europa.eu/api/release-notes)

The capacity map and Redispatch are independently dated. The command can reuse the December 2026 snapshots or take reviewed replacements via **--geo-dir** and **--redispatch-dir**. For full-year Redispatch, run the downloader with **--start-year 2024 --as-of 2026-12-31 --output <raw-folder>** and run the Redispatch builder with the updated SMARD chart CSV, verified geographic bridge, plant register and the same cutoff. Use **--help** for the local paths. For a newer MaStR snapshot, run the archive normalization and geographic build with that archive’s actual date. If SMARD regional data lag, the draft compares the same contiguous months in the two years and preserves the published cutoff. [Redispatch downloader](../ingestion/download_redispatch.py) · [Redispatch builder](../ingestion/build_redispatch.py) · [MaStR/BKG builder](../ingestion/build_bavaria_geo.py)

After reviewing the draft and checking published SMARD annual figures when available, apply the annual section to the shared findings in a Git checkout. The command validates the release and its hashes. Review the diff and commit the Markdown to the GitHub branch deployed by Streamlit.

~~~powershell
uv run --locked --extra demo python scripts/update_year_close.py apply-findings --release-root $annual
git diff -- docs/PROJECT_FINDINGS.md
~~~

The public findings are aggregate results and scenario outputs. The interactive Community Cloud tabs use the bundled synthetic fixture. Run the new historical marts locally using the explicit data root and release ID.

### Annual comparison in Streamlit

The [public 2026 vs 2025 section](https://bavaria-energy-analytics.streamlit.app/?section=2026+vs+2025) uses a compact export of the full synthetic annual findings and 24 monthly chart rows. Generate that export from a verified synthetic annual release.

~~~powershell
uv run --locked --extra demo python scripts/export_cloud_annual.py --source data/local/year-close-schedule-fixture/2027-01-04
~~~

Locally, the same view detects completed historical releases in `data/local/year-close` on the next page load or refresh. It prefers the full release to the market-only quarterly baseline. Use `-AnnualRoot` with the Windows launcher to view a specific release.

## Quarterly market updates in 2027

The quarterly script compares one closed 2027 quarter with the same quarter from the verified 2026 annual release. It reports hourly and native 15-minute market metrics separately. The same run combines the archived 2026 Forchheim hourly irradiance with new SARAH-3 satellite estimates for the selected 2027 quarter and recalculates Price drivers. The paired CSV and Parquet outputs include German PV, wind, demand, joint price-driver groups and a local month-by-hour comparison of negative-price shares and residual load. The draft summarizes the irradiance overlap and the largest month-by-hour change with both denominators. Each quarter has a separate manifest and entry in the shared findings.

The hourly layers require complete SMARD and Forchheim coverage for both windows. The comparison uses local calendar dates in Europe/Berlin and joins input series by UTC delivery start. If a provider's archive is incomplete after quarter close, retry once the full window becomes available. The annual 2025–2026 scenario comparison remains the benchmark. Redispatch and MaStR can be refreshed separately with their own dates.

~~~powershell
$quarter = 'data/local/quarterly/2027-Q1'
uv run --locked --extra demo python scripts/update_quarter.py build --quarter 1 --baseline $annual --output $quarter
uv run --locked --extra demo python scripts/update_quarter.py apply-findings --quarter-root $quarter
git diff -- docs/PROJECT_FINDINGS.md
~~~

Use quarter 2, 3 or 4 after the corresponding calendar quarter closes. Use a new output directory for a revised pull. Applying a revised quarter refreshes its existing section in Streamlit and GitHub. All publication steps use the same findings document and normal Git review.

The public [Quarterly updates demo](https://bavaria-energy-analytics.streamlit.app/?section=Quarterly+updates) uses a compact export of the synthetic Q1 rehearsal. It includes daily averages, quarter totals and the 72 month-by-hour comparison cells. GitHub Actions compares the published export with a fresh full build on Windows and Ubuntu.

~~~powershell
uv run --locked --extra demo python scripts/export_cloud_quarter.py --source data/local/quarterly-fixture
~~~

### Offline rehearsal

~~~powershell
uv run --locked --extra demo python scripts/update_year_close.py build --synthetic --release 2027-01-15 --output data/local/year-close-fixture
uv run --locked --extra demo python scripts/update_quarter.py build --synthetic --quarter 1 --baseline data/local/year-close-fixture --output data/local/quarterly-fixture
~~~

These commands generate complete test windows without external data downloads. The annual result can be opened in Streamlit using its rehearsal output and release ID. The quarterly result includes `quarter_findings.md`, `quarter_manifest.json`, `weather/` and `price-drivers/`. The Q1 test checks 2,159 hourly deliveries per year including the spring clock change, as well as 8,636 native 15-minute deliveries per year. Both publication commands reject synthetic drafts.

### Scheduled local quarterly run

The local runner uses Europe/Berlin delivery dates. The first possible close dates for Q1 through Q4 are 1 April 2027, 1 July 2027, 1 October 2027 and 1 January 2028. It looks for a verified historical 2026 annual release under `data/local/year-close`. Use `--baseline` to select a release in another directory.

~~~powershell
uv run --locked --extra demo python -X utf8 scripts/run_quarterly_updates.py
~~~

The runner checks every closed 2027 quarter. A new release requires complete SMARD price and power data, complete hourly Forchheim irradiance, and exact hourly reconciliation with the matched 2026 window. Each validated result is saved under `data/local/quarterly/2027-Qn` and appears automatically in the local **Quarterly updates** view. The runner validates completed releases on later checks and only retries quarters whose releases are still missing. `automation_status.json` records state changes and completion. When a provider is late or a build fails, `logs/2027-Qn.log` records the cause for the next check.

Review `quarter_findings.md` before applying it to the shared findings page. The quarterly apply command above prepares the text used by GitHub and Streamlit. The scheduled build stops at the local draft and is complete once all four quarters are ready.

The same runner can rehearse the calendar and retry logic offline with a synthetic annual release. Use a separate directory for rehearsal output.

~~~powershell
uv run --locked --extra demo python -X utf8 scripts/run_quarterly_updates.py --synthetic --as-of 2027-04-05 --baseline data/local/year-close-rehearsal/2027-01-15 --output data/local/quarterly-schedule-rehearsal
~~~

The Windows and Ubuntu CI matrix runs the scheduler across all four synthetic quarter closes and repeats the final run to verify that completed releases are reused.
