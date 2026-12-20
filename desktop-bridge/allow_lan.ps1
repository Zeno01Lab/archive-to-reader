#Requires -RunAsAdministrator
[CmdletBinding(SupportsShouldProcess, DefaultParameterSetName='Add')]
param(
    [Parameter(Mandatory, ParameterSetName='Add')][string]$PhoneAddress,
    [Parameter(Mandatory, ParameterSetName='Remove')][switch]$Remove
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'task_identity.ps1')

function ConvertTo-BridgePrivateIPv4 {
    param([string]$Address)
    $ip = [Net.IPAddress]::Parse($Address)
    $b = $ip.GetAddressBytes()
    if ($b.Length -ne 4 -or $ip.ToString() -cne $Address -or -not (
        $b[0] -eq 10 -or
        ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or
        ($b[0] -eq 192 -and $b[1] -eq 168)
    )) {
        throw 'Use exactly one private LAN IPv4 address for each device. Loopback needs no firewall rule.'
    }
    return $ip
}

function Test-BridgePeer {
    param([Net.IPAddress]$LocalIP, [Net.IPAddress]$PeerIP, [int]$PrefixLength)
    if ($PrefixLength -lt 1 -or $PrefixLength -gt 30 -or $LocalIP.Equals($PeerIP)) { return $false }
    $localBytes = $LocalIP.GetAddressBytes()
    $peerBytes = $PeerIP.GetAddressBytes()
    $hasZero = $hasOne = $false
    for ($i = 0; $i -lt 4; $i++) {
        $bits = [Math]::Min(8, [Math]::Max(0, $PrefixLength - 8 * $i))
        $mask = (255 -shl (8 - $bits)) -band 255
        if (($localBytes[$i] -band $mask) -ne ($peerBytes[$i] -band $mask)) { return $false }
        $suffix = 255 -bxor $mask
        $hasZero = $hasZero -or (($peerBytes[$i] -band $suffix) -ne $suffix)
        $hasOne = $hasOne -or (($peerBytes[$i] -band $suffix) -ne 0)
    }
    return ($hasZero -and $hasOne)  # Exclude subnet and broadcast addresses.
}

$name = (Get-BridgeName) + '-Phone'
$display = "Clipping Cabinet - one phone ($name)"
$existing = Get-NetFirewallRule -Name $name -PolicyStore PersistentStore -ErrorAction SilentlyContinue
if ($Remove) {
    if (-not $existing) { Write-Output 'No matching firewall rule found.'; return }
    if ($existing.DisplayName -ne $display -or $existing.Group -ne $name) {
        throw 'The rule identity differs. Refusing to remove it.'
    }
    if ($PSCmdlet.ShouldProcess($name, 'Remove this checkout firewall rule')) {
        Remove-NetFirewallRule -InputObject $existing
        Write-Output "Removed firewall rule $name."
    }
    return
}
if ($existing) { throw 'Rule already exists. Inspect it or use allow_lan.ps1 -Remove first.' }
Assert-BridgeConfigured
$config = Get-Content -LiteralPath (Join-Path $PSScriptRoot '.private\config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$localIP = ConvertTo-BridgePrivateIPv4 $config.host
$peerIP = ConvertTo-BridgePrivateIPv4 $PhoneAddress
$port = $config.port
if (($port -isnot [int] -and $port -isnot [long]) -or $port -lt 1 -or $port -gt 65535) {
    throw 'Expected a single TCP port from 1 to 65535.'
}
$interfaces = @(Get-NetIPAddress -AddressFamily IPv4 -IPAddress $localIP.ToString() -AddressState Preferred)
if ($interfaces.Count -ne 1 -or -not (Test-BridgePeer $localIP $peerIP $interfaces[0].PrefixLength)) {
    throw 'Choose one local interface and one phone on the same subnet.'
}
$profiles = @(Get-NetConnectionProfile -InterfaceIndex $interfaces[0].InterfaceIndex)
if ($profiles.Count -ne 1 -or $profiles[0].NetworkCategory -ne 'Private') {
    throw 'Only an existing Private network is supported.'
}
$rule = @{
    Name = $name
    DisplayName = $display
    Group = $name
    Direction = 'Inbound'
    Action = 'Allow'
    Profile = 'Private'
    Protocol = 'TCP'
    LocalAddress = $localIP.ToString()
    LocalPort = $port
    RemoteAddress = $peerIP.ToString()
    Program = Get-BridgePython
    EdgeTraversalPolicy = 'Block'
    PolicyStore = 'PersistentStore'
}
if ($PSCmdlet.ShouldProcess("$localIP on TCP $port", "Allow $peerIP on the Private profile for $($rule.Program)")) {
    New-NetFirewallRule @rule | Out-Null
    Write-Output "Installed firewall rule $name. Use allow_lan.ps1 -Remove when finished."
}
