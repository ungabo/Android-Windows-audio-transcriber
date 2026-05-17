param(
    [string]$ShortcutName = "Audio Transcriber Watchdog.lnk",
    [int]$Port = 8765,
    [string]$HostAddress = "127.0.0.1"
)

$ErrorActionPreference = "Stop"
$serviceRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$vbsScript = Join-Path $serviceRoot "run-watchdog-hidden.vbs"

if (-not (Test-Path $vbsScript)) {
    throw "Missing hidden watchdog launcher: $vbsScript"
}

$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir $ShortcutName

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = "wscript.exe"
$shortcut.Arguments = "`"$vbsScript`" `"$HostAddress`" `"$Port`""
$shortcut.WorkingDirectory = $serviceRoot
$shortcut.Description = "Keeps the Audio Transcriber Windows service running for the Android app."
$shortcut.Save()

Start-Process -FilePath "wscript.exe" -ArgumentList "`"$vbsScript`" `"$HostAddress`" `"$Port`"" -WorkingDirectory $serviceRoot -WindowStyle Hidden

Write-Host "Installed Startup watchdog shortcut:"
Write-Host $shortcutPath
Write-Host "It checks once per minute and starts the server if it is not listening."
Write-Host "Target: http://$HostAddress`:$Port"
