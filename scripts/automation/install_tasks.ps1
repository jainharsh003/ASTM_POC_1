<#
.SYNOPSIS
  Runs the password-expiry automation unattended on this PC (current user, no admin needed).

.DESCRIPTION
  Registers "ASTM Password Automation" in Windows Task Scheduler. At logon it starts the
  control center in LIVE mode, without a console window:
    - runs a full cycle at startup (catches up anything missed while the PC was off)
    - runs again every day at PWEXP_SCHEDULE_HOUR:PWEXP_SCHEDULE_MINUTE (.env)
    - each cycle: sync IAM-completed tickets -> update list -> raise due tickets -> notify
    - dashboard: http://127.0.0.1:<Port>/
  If the process stops, Task Scheduler restarts it (3 attempts, 1 minute apart).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\automation\install_tasks.ps1
  powershell -ExecutionPolicy Bypass -File scripts\automation\install_tasks.ps1 -StartNow
#>
[CmdletBinding()]
param(
    [int]$Port = 8765,
    [switch]$StartNow
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Pythonw  = Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"
$TaskName = "ASTM Password Automation"
$User     = "$env:USERDOMAIN\$env:USERNAME"

if (-not (Test-Path $Pythonw)) {
    throw "Virtual environment not found at $Pythonw. Run 'uv sync --all-extras' in $RepoRoot first."
}

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
$action    = New-ScheduledTaskAction -Execute $Pythonw `
    -Argument "-m control_center --mode live --port $Port --no-browser" -WorkingDirectory $RepoRoot
$trigger   = New-ScheduledTaskTrigger -AtLogOn -User $User

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Force `
    -Description "Service-account password automation (live). Dashboard: http://127.0.0.1:$Port/  Repo: $RepoRoot" | Out-Null
Write-Host "Registered '$TaskName': starts at logon, dashboard http://127.0.0.1:$Port/"

if ($StartNow) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Started. Open http://127.0.0.1:$Port/ in a few seconds."
}

Write-Host ""
Write-Host "Status : Get-ScheduledTask -TaskName '$TaskName' | Get-ScheduledTaskInfo"
Write-Host "Stop   : Stop-ScheduledTask -TaskName '$TaskName'"
Write-Host "Remove : scripts\automation\uninstall_tasks.ps1"
