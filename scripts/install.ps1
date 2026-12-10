$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Python = if ($env:PYTHON) { $env:PYTHON } else { "py" }
$Venv = Join-Path $Root ".venv"

if (Get-Command pipx -ErrorAction SilentlyContinue) {
  Write-Host "使用 pipx 安装..."
  pipx install --force $Root
  Write-Host "安装完成：$(Get-Command ayla | Select-Object -ExpandProperty Source)"
  exit 0
}

Write-Host "创建 venv：$Venv"
& $Python -m venv $Venv
& (Join-Path $Venv "Scripts/python.exe") -m pip install --upgrade pip
& (Join-Path $Venv "Scripts/python.exe") -m pip install -e $Root

$Bin = Join-Path $env:USERPROFILE ".local\bin"
New-Item -ItemType Directory -Force -Path $Bin | Out-Null
$Cmd = Join-Path $Bin "ayla.cmd"
$Exe = Join-Path $Venv "Scripts\ayla.exe"
$Content = "@echo off" + [Environment]::NewLine + '"' + $Exe + '" %*' + [Environment]::NewLine
Set-Content -Path $Cmd -Value $Content -Encoding ASCII

Write-Host ""
Write-Host "已创建：$Cmd"
Write-Host "请把 $Bin 加入 PATH："
Write-Host "  setx PATH \"$Bin;%PATH%\""
Write-Host "然后重新打开终端，执行：ayla --help"
Write-Host "首次使用：ayla login --base-url https://<server>/api/v1"
