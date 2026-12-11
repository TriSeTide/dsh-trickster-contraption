$ErrorActionPreference = "Stop"

# Developer install: create a local venv and install the CLI in editable mode.
# npm users do not need this script; the platform subpackage already carries a
# prebuilt ayla executable.
#
# ASCII-only on purpose: Windows PowerShell 5.1 reads BOM-less UTF-8 as ANSI and
# mangles non-ASCII strings.

$Root = Split-Path -Parent $PSScriptRoot
$Python = if ($env:PYTHON) { $env:PYTHON } else { "py" }
$Venv = Join-Path $Root ".venv"

if (Get-Command pipx -ErrorAction SilentlyContinue) {
  Write-Host "Installing with pipx..."
  pipx install --force $Root
  Write-Host "Installed: $((Get-Command ayla).Source)"
  exit 0
}

Write-Host "Creating venv: $Venv"
& $Python -m venv $Venv
if ($LASTEXITCODE -ne 0) { throw "venv creation failed" }
& (Join-Path $Venv "Scripts/python.exe") -m pip install --upgrade pip
& (Join-Path $Venv "Scripts/python.exe") -m pip install -e $Root

$Bin = Join-Path $env:USERPROFILE ".local\bin"
New-Item -ItemType Directory -Force -Path $Bin | Out-Null
$Cmd = Join-Path $Bin "ayla.cmd"
$Exe = Join-Path $Venv "Scripts\ayla.exe"
$Content = "@echo off" + [Environment]::NewLine + '"' + $Exe + '" %*' + [Environment]::NewLine
Set-Content -Path $Cmd -Value $Content -Encoding ASCII

Write-Host ""
Write-Host "Created: $Cmd"
Write-Host "Add this directory to PATH:"
Write-Host ('  setx PATH "' + $Bin + ';%PATH%"')
Write-Host "Then open a new terminal and run: ayla --help"
Write-Host "First use: ayla login --base-url https://<server>/api/v1"
