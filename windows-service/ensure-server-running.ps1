param(
    [int]$Port = 8765,
    [string]$HostAddress = "127.0.0.1"
)

$ErrorActionPreference = "Stop"
$serviceRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$startScript = Join-Path $serviceRoot "start-server.ps1"

$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -in @($HostAddress, "0.0.0.0", "::", "::1") } |
    Select-Object -First 1

if ($listening) {
    exit 0
}

$argument = "-NoProfile -ExecutionPolicy Bypass -File `"$startScript`" -Port $Port -HostAddress $HostAddress"
Start-Process -FilePath powershell.exe -ArgumentList $argument -WorkingDirectory $serviceRoot -WindowStyle Hidden
