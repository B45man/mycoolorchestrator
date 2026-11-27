#Requires -Version 7
$ErrorActionPreference = 'Stop'

if (-not $IsWindows) {
    Write-Error 'The orchestrator supports Windows only.'
    exit 1
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error 'uv is required (Spec Kit needs it too): https://docs.astral.sh/uv/getting-started/installation/'
    exit 1
}

uv run --no-project --quiet python (Join-Path $PSScriptRoot 'install.py') @args
exit $LASTEXITCODE
