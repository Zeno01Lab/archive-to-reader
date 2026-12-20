[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'task_identity.ps1')
$name = Get-BridgeName
$task = Get-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction SilentlyContinue
if (-not $task) {
    Write-Output 'No matching logon task found.'
    return
}
$actions = @($task.Actions)
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
if ($actions.Count -ne 1 -or
    $actions[0].Execute -ne (Get-BridgePython -Windowed) -or
    $actions[0].Arguments -ne (Get-BridgeArguments) -or
    $actions[0].WorkingDirectory -ne $PSScriptRoot -or
    -not (Test-BridgeTaskUser $task.Principal.UserId $sid)) {
    throw 'The task identity differs. Refusing to remove it.'
}
if ($PSCmdlet.ShouldProcess($name, 'Remove this logon task')) {
    Unregister-ScheduledTask -InputObject $task -Confirm:$false
    Write-Output 'Logon task removed. To stop a running supervisor, use stop_bridge.ps1.'
}
