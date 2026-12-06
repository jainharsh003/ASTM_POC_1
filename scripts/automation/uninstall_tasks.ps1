<#
.SYNOPSIS
  Removes the password-automation scheduled task (and tasks from earlier versions of this script).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\automation\uninstall_tasks.ps1
#>
$ErrorActionPreference = "Stop"
foreach ($name in @("ASTM Password Automation", "ASTM Password Expiry - Daily Run", "ASTM Mock ServiceNow")) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($task) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "Removed '$name'."
    } else {
        Write-Host "'$name' was not registered."
    }
}
