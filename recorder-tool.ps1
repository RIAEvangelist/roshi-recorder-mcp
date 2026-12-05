<#
.SYNOPSIS
  Standalone CLI wrapper for Roshi's Recorder MCP (no AI client required).
.EXAMPLE
  .\recorder-tool.ps1 doctor
  .\recorder-tool.ps1 auth login --alias personal
  .\recorder-tool.ps1 sync --all
  .\recorder-tool.ps1 search "coercive control"
  .\recorder-tool.ps1 listen <recording_id> --query "watch commander"
  .\recorder-tool.ps1 policy lock
#>
$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot
$VenvPy = Join-Path $env:USERPROFILE ".cache\roshi-recorder-mcp\venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    $LocalVenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $LocalVenvPy) {
        $VenvPy = $LocalVenvPy
    } else {
        Write-Host "[roshi-recorder-mcp] Bootstrapping Python environment first..." -ForegroundColor Cyan
        & (Join-Path $RepoRoot "setup.ps1")
    }
}
$env:PYTHONPATH = $RepoRoot
& $VenvPy -m recorder_mcp.cli @args
exit $LASTEXITCODE
