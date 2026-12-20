[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'task_identity.ps1')
Assert-BridgeConfigured
$python = Get-BridgePython -Windowed
# The same supervisor lock also guards the optional logon task.
if ($PSCmdlet.ShouldProcess($PSScriptRoot, 'Start the local receiver supervisor')) {
    Start-Process -FilePath $python -ArgumentList (Get-BridgeArguments) -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    Write-Output 'Start requested. See .private\supervisor.log for status.'
}
