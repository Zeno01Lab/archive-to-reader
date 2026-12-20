# Definitions only. A checkout and the current Windows account share one ID.
function Get-BridgeName {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $root = [IO.Path]::GetFullPath($PSScriptRoot).ToUpperInvariant()
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $digest = $hash.ComputeHash([Text.Encoding]::UTF8.GetBytes("$sid|$root"))
        return 'ClippingCabinet-' + [BitConverter]::ToString($digest, 0, 10).Replace('-', '')
    } finally {
        $hash.Dispose()
    }
}

function Get-BridgePython {
    param([switch]$Windowed)
    $exe = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    if ($Windowed) { $exe = Join-Path ([IO.Path]::GetDirectoryName($exe)) 'pythonw.exe' }
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
        throw 'Install Python 3.12 with python.exe and pythonw.exe on PATH.'
    }
    return $exe
}

function Get-BridgeArguments {
    $supervisor = Join-Path $PSScriptRoot 'supervisor.py'
    $config = Join-Path $PSScriptRoot '.private\config.json'
    return '-B "' + $supervisor + '" --config "' + $config + '"'
}

function Assert-BridgeConfigured {
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.private\config.json') -PathType Leaf)) {
        throw 'Run configure_local.py first.'
    }
    foreach ($name in @('server.py', 'supervisor.py')) {
        if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $name) -PathType Leaf)) {
            throw "Missing $name in this checkout."
        }
    }
}

function Test-BridgeTaskUser {
    param([string]$TaskUser, [string]$ExpectedSid)
    try {
        if ($TaskUser -match '^S-1-') {
            $resolvedSid = ([Security.Principal.SecurityIdentifier]$TaskUser).Value
        } else {
            $resolvedSid = ([Security.Principal.NTAccount]$TaskUser).Translate(
                [Security.Principal.SecurityIdentifier]).Value
        }
        return $resolvedSid -eq $ExpectedSid
    } catch {
        return $false
    }
}
