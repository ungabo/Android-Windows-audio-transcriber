param(
    [int]$Port = 8765,
    [string]$HostAddress = "127.0.0.1"
)

$ErrorActionPreference = "Continue"
$serviceRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$ensureScript = Join-Path $serviceRoot "ensure-server-running.ps1"
$created = $false
$mutex = New-Object System.Threading.Mutex($true, "AudioTranscriberWatchdog_$Port", [ref]$created)

if (-not $created) {
    exit 0
}

try {
    while ($true) {
        try {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ensureScript -Port $Port -HostAddress $HostAddress
        } catch {
        }
        Start-Sleep -Seconds 60
    }
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
