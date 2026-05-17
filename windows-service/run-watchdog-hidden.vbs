Option Explicit

Dim shell, fso, scriptDir, hostAddress, port, command
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
hostAddress = "127.0.0.1"
port = "8765"

If WScript.Arguments.Count >= 1 Then
    hostAddress = WScript.Arguments.Item(0)
End If

If WScript.Arguments.Count >= 2 Then
    port = WScript.Arguments.Item(1)
End If

command = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File " & _
    Chr(34) & scriptDir & "\watchdog-loop.ps1" & Chr(34) & _
    " -Port " & port & " -HostAddress " & Chr(34) & hostAddress & Chr(34)

shell.Run command, 0, False
