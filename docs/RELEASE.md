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
