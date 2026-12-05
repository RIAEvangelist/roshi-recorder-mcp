<#
.SYNOPSIS
  Zero-friction setup helper for Roshi's Recorder MCP Antigravity Plugin & CLI (Windows).
.PARAMETER InstallPlugin
  Copy this plugin into ~/.gemini/config/plugins/roshi-recorder-mcp for Antigravity auto-discovery.
.PARAMETER InstallChromium
  Download Playwright's bundled Chromium (only needed if Chrome/Edge is not installed on this machine).
#>
param(
    [switch]$InstallPlugin,
    [switch]$InstallChromium
)

$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot

Write-Host "==> Checking Python..." -ForegroundColor Cyan
$py = Get-Command python -ErrorAction Stop
Write-Host "    Found: $($py.Source)"

Write-Host "==> Checking installed browsers (Chrome / Edge)..." -ForegroundColor Cyan
$chrome = @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
    "$env:LocalAppData\Google\Chrome\Application\chrome.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($chrome) {
    Write-Host "    Found system browser: $chrome (Playwright will reuse this directly!)" -ForegroundColor Green
} else {
    Write-Host "    No system Chrome/Edge detected — consider running with -InstallChromium." -ForegroundColor Yellow
}

if ($InstallPlugin) {
    $Target = Join-Path $env:USERPROFILE ".gemini\config\plugins\roshi-recorder-mcp"
    Write-Host "==> Installing Roshi's Recorder MCP plugin to $Target ..." -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    $Items = @(
        "plugin.json",
        "mcp_config.json",
        "pyproject.toml",
        "README.md",
        "LICENSE",
        "bootstrap_mcp.py",
        "run_mcp.py",
        "setup.ps1",
        "setup.sh",
        "recorder-tool.ps1",
        "assets",
        "rules",
        "skills",
        "recorder_mcp"
    )
    foreach ($item in $Items) {
        $src = Join-Path $RepoRoot $item
        $dst = Join-Path $Target $item
        if (Test-Path $src) {
            if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
            Copy-Item -Recurse -Force $src $dst
        }
    }
    Get-ChildItem -Path $Target -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "    Plugin installed!" -ForegroundColor Green
}

Write-Host "==> Pre-warming Python environment (mcp, httpx, playwright, imageio-ffmpeg)..." -ForegroundColor Cyan
$VenvDir = Join-Path $env:USERPROFILE ".cache\roshi-recorder-mcp\venv"
if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
    python -m venv $VenvDir
}
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
& $VenvPy -m pip install --quiet --upgrade pip
& $VenvPy -m pip install --quiet "mcp>=2.0.0" "httpx>=0.27.0" "playwright>=1.48.0" "imageio-ffmpeg>=0.5.1"
"ok" | Set-Content -Path (Join-Path $VenvDir ".deps_ready_v1") -Encoding ASCII
Write-Host "    Python environment ready at $VenvDir" -ForegroundColor Green

if ($InstallChromium) {
    Write-Host "==> Installing Playwright Chromium..." -ForegroundColor Cyan
    & $VenvPy -m playwright install chromium
}

Write-Host ""
Write-Host "All set! Next steps:" -ForegroundColor Green
Write-Host "  - In Antigravity, ask: 'Run recorder doctor and connect my Google Recorder account'"
Write-Host "  - Or from CLI: .\recorder-tool.ps1 auth login --alias personal"
Write-Host "  - Bulk sync vault: .\recorder-tool.ps1 sync --all"
