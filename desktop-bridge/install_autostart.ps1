[CmdletBinding(SupportsShouldProcess)]
param([switch]$StartNow)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'task_identity.ps1')
Assert-BridgeConfigured
$name = Get-BridgeName
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (Get-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction SilentlyContinue) {
    throw 'Task already exists. Inspect it or use remove_autostart.ps1 first.'
}
$action = New-ScheduledTaskAction -Execute (Get-BridgePython -Windowed) -Argument (Get-BridgeArguments) -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
$trigger.Delay = 'PT15S'
$principal = New-ScheduledTaskPrincipal -UserId $identity.User.Value -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartInterval (New-TimeSpan -Minutes 1) -RestartCount 3
if ($PSCmdlet.ShouldProcess($name, 'Install a limited logon task for this user and checkout')) {
    Register-ScheduledTask -TaskPath '\' -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Supervise this Clipping Cabinet receiver after logon.' | Out-Null
    Write-Output "Installed logon task $name."
    if ($StartNow) { & (Join-Path $PSScriptRoot 'start_bridge.ps1') }
}
