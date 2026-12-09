param(
    [int]$Port = 8501,
    [string]$DataRoot,
    [string]$Release,
    [string]$QuarterRoot,
    [string]$AnnualRoot
)
$ErrorActionPreference = 'Stop'
if ($DataRoot) { $env:BAVARIA_DATA_ROOT = (Resolve-Path -LiteralPath $DataRoot).Path }
if ($Release) { $env:BAVARIA_RELEASE = $Release }
if ($QuarterRoot) { $env:BAVARIA_QUARTER_ROOT = (Resolve-Path -LiteralPath $QuarterRoot).Path }
if ($AnnualRoot) { $env:BAVARIA_ANNUAL_ROOT = (Resolve-Path -LiteralPath $AnnualRoot).Path }
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:STREAMLIT_THEME_BASE = 'light'
$env:STREAMLIT_THEME_PRIMARY_COLOR = '#0A7064'
$env:STREAMLIT_THEME_BACKGROUND_COLOR = '#F2F6F4'
$env:STREAMLIT_THEME_SECONDARY_BACKGROUND_COLOR = '#E8F0EC'
$env:STREAMLIT_THEME_TEXT_COLOR = '#17362F'
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = 'false'
$root = Split-Path -Parent $PSScriptRoot
uv run --locked --extra demo --project $root python -m streamlit run (Join-Path $PSScriptRoot 'app.py') --server.address 127.0.0.1 --server.port $Port --server.headless true --client.toolbarMode minimal
exit $LASTEXITCODE
