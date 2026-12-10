$ErrorActionPreference = "Stop"
$Bin = Join-Path $env:USERPROFILE ".local\bin"
$Cmd = Join-Path $Bin "ayla.cmd"
if (Test-Path $Cmd) { Remove-Item -LiteralPath $Cmd -Force }
Write-Host "已移除 $Cmd"
Write-Host "venv/配置未删除：$HOME\.ayla-cli"
