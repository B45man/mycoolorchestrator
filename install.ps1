$ErrorActionPreference = 'Stop'

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error 'uv is required (Spec Kit needs it too): https://docs.astral.sh/uv/getting-started/installation/'
    exit 1
}

uv run --no-project --quiet python (Join-Path $PSScriptRoot 'install.py') @args
exit $LASTEXITCODE
