param(
    [int]$Port = 8765,
    [string]$HostAddress = "0.0.0.0"
)

$ErrorActionPreference = "Stop"
$serviceRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $serviceRoot

$python = (Get-Command python.exe -ErrorAction SilentlyContinue)
if (-not $python) {
    $python = (Get-Command py.exe -ErrorAction SilentlyContinue)
}
if (-not $python) {
    throw "Python was not found on PATH."
}

if ($python.Source -like "*py.exe") {
    & $python.Source -3 "$serviceRoot\transcribe_server.py" --host $HostAddress --port $Port
} else {
    & $python.Source "$serviceRoot\transcribe_server.py" --host $HostAddress --port $Port
}
