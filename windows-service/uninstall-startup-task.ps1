param(
    [string]$ShortcutName = "Audio Transcriber Watchdog.lnk"
)

$ErrorActionPreference = "Stop"
$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir $ShortcutName
if (Test-Path $shortcutPath) {
    Remove-Item $shortcutPath -Force
    Write-Host "Removed Startup watchdog shortcut:"
    Write-Host $shortcutPath
} else {
    Write-Host "Startup watchdog shortcut was not found:"
    Write-Host $shortcutPath
}
