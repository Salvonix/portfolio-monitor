<#
.SYNOPSIS
  Registers the monitor's Windows scheduled tasks: the window at logon, the before-the-open job and the
  after-the-close job. Run it once from the repository folder, in a normal (not admin) PowerShell:

      .\scripts\install_tasks.ps1            # paper account
      .\scripts\install_tasks.ps1 -Real      # real account (read-only)
      .\scripts\install_tasks.ps1 -Remove    # remove the three tasks

  All three start through pythonw.exe, so no console window opens. The pre job is registered at 22:00 and
  23:00 Tokyo and only runs at the one that falls before the New York open (23:00 in winter, 22:00 in
  summer); the post job runs at 07:00 Tokyo, Tuesday to Saturday (after Monday to Friday's close).
#>
param(
    [switch]$Real,
    [switch]$Remove,
    [string]$Python = (Join-Path $PSScriptRoot "..\.venv\Scripts\pythonw.exe")
)
$ErrorActionPreference = "Stop"
$names = "portfolio-monitor window", "portfolio-monitor pre-open", "portfolio-monitor post-close"

if ($Remove) {
    foreach ($n in $names) {
        Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "removed $n"
    }
    return
}

$Python = (Resolve-Path $Python).Path
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$account = if ($Real) { " --real" } else { "" }
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
$weekdays = "Monday", "Tuesday", "Wednesday", "Thursday", "Friday"
$afterClose = "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"

$tasks = @(
    @{ Name = $names[0]; Args = "-m portmon overlay$account"; Triggers = @(New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) },
    @{ Name = $names[1]; Args = "-m portmon daily --when pre$account"; Triggers = @(
        New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At "22:00"
        New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At "23:00") },
    @{ Name = $names[2]; Args = "-m portmon daily --when post$account"; Triggers = @(
        New-ScheduledTaskTrigger -Weekly -DaysOfWeek $afterClose -At "07:00") }
)
foreach ($t in $tasks) {
    $action = New-ScheduledTaskAction -Execute $Python -Argument $t.Args -WorkingDirectory $repo
    $s = $settings
    if ($t.Name -eq $names[0]) {
        $s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit ([TimeSpan]::Zero)        # the window runs until you close it
    }
    Register-ScheduledTask -TaskName $t.Name -Action $action -Trigger $t.Triggers -Settings $s -Force | Out-Null
    Write-Host "registered $($t.Name): pythonw $($t.Args)"
}
Write-Host "Logs: $env:LOCALAPPDATA\portfolio-monitor\portmon.log"
