param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
$name = "ZhongYuAI-$($user.User.Value)"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    return
}
$exe = (Resolve-Path "$PSScriptRoot\ZhongYuAI.exe").Path
$action = New-ScheduledTaskAction -Execute $exe -Argument '--background' -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user.Name
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Trigger $trigger -Action $action -Settings $settings -User $user.Name -Force
