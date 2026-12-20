[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'task_identity.ps1')
$exe = Get-BridgePython -Windowed
$source = Join-Path $PSScriptRoot 'desktop.pyw'
if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw 'Missing desktop panel.' }
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$link = Join-Path $desktop 'Clipping Cabinet.lnk'
if (Test-Path -LiteralPath $link) { throw 'The desktop link already exists. No file was overwritten.' }
if ($PSCmdlet.ShouldProcess($link, 'Create a desktop shortcut')) {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($link)
    $shortcut.TargetPath = $exe
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.Arguments = '-B "' + $source + '"'
    $shortcut.Description = 'Clipping Cabinet desktop panel'
    $shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,264"
    $shortcut.Save()
    $saved = $shell.CreateShortcut($link)
    if ($saved.TargetPath -ne $exe -or $saved.Arguments -ne $shortcut.Arguments) {
        throw 'Desktop link verification failed.'
    }
    Write-Output $link
}
