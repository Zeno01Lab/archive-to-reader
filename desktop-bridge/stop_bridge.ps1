[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference = 'Stop'
# A stop request is valid for just one supervisor session. Never signal a PID.
$active = Join-Path $PSScriptRoot '.private\supervisor.active'
$request = Join-Path $PSScriptRoot '.private\supervisor.stop'
if (-not (Test-Path -LiteralPath $active -PathType Leaf)) {
    Write-Output 'No supervisor is recorded here. Use Ctrl+C for a foreground server.'
    return
}
$session = [IO.File]::ReadAllText($active)
if ($session -cnotmatch '\A[0-9a-f]{32}\z') { throw 'Invalid supervisor session marker.' }
if ($PSCmdlet.ShouldProcess($PSScriptRoot, 'Stop this supervisor and its own receiver')) {
    [IO.File]::WriteAllText($request, $session, [Text.Encoding]::ASCII)
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    do {
        Start-Sleep -Milliseconds 250
        try {
            $changed = [IO.File]::ReadAllText($active) -cne $session
        } catch [IO.FileNotFoundException] {
            $changed = $true
        }
        if ($changed) {
            Write-Output 'The requested supervisor session ended.'
            return
        }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'No acknowledgement within 30 seconds. Check .private\supervisor.log. No process was forcibly stopped by this script.'
}
