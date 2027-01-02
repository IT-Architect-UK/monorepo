<#
.SYNOPSIS
    Installs the WireGuard app if it is missing, and gives it one tunnel.

.DESCRIPTION
    Started by launcher\vpn.py with administrator rights, in a window of its
    own. Writes what went wrong, or DONE, to the log file.

    The app reads its tunnels from a folder that only administrators can open. It
    encrypts a tunnel it finds there, and deletes the readable file. See
    https://git.zx2c4.com/wireguard-windows/about/docs/enterprise.md
#>
[CmdletBinding()]
param(
    # The tunnel, as a WireGuard .conf file. Its name is the tunnel's name.
    [Parameter(Mandatory)]
    [string] $Config,

    # File for the result.
    [Parameter(Mandatory)]
    [string] $Log
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$program = Join-Path $env:ProgramFiles 'WireGuard\wireguard.exe'
$folder = Join-Path $env:ProgramFiles 'WireGuard\Data\Configurations'
$name = [IO.Path]::GetFileNameWithoutExtension($Config)
$readable = Join-Path $folder "$name.conf"
$encrypted = "$readable.dpapi"

# Waits until the test is true, for at most this many seconds.
function Wait-Until([scriptblock] $Test, [int] $Seconds, [string] $Otherwise) {
    $end = (Get-Date).AddSeconds($Seconds)
    while (-not (& $Test)) {
        if ((Get-Date) -gt $end) { throw $Otherwise }
        Start-Sleep -Milliseconds 500
    }
}

try {
    if (-not (Test-Path $program)) {
        Write-Host 'Installing the WireGuard app...'
        winget install --id WireGuard.WireGuard --exact --source winget --silent `
            --accept-package-agreements --accept-source-agreements
        if (-not (Test-Path $program)) { throw "winget could not install the WireGuard app (exit code $LASTEXITCODE)." }
    }

    # The service behind the app: it makes the folder and encrypts what is put in.
    $manager = Get-Service WireGuardManager -ErrorAction SilentlyContinue
    if (-not $manager) {
        Start-Process $program -ArgumentList '/installmanagerservice' -Wait
    } elseif ($manager.Status -ne 'Running') {
        Start-Service WireGuardManager
    }
    Wait-Until { Test-Path $folder } 30 'The WireGuard app did not start.'

    # A tunnel with this name from before: switch it off and replace it.
    if (Get-Service "WireGuardTunnel`$$name" -ErrorAction SilentlyContinue) {
        Start-Process $program -ArgumentList "/uninstalltunnelservice $name" -Wait
    }
    if (Test-Path $encrypted) { Remove-Item $encrypted -Force }

    Copy-Item $Config $readable
    try {
        Wait-Until { (Test-Path $encrypted) -and -not (Test-Path $readable) } 30 'The WireGuard app did not take the tunnel.'
    } finally {
        # Never leave the readable copy behind: it holds the private key.
        if (Test-Path $readable) { Remove-Item $readable -Force }
    }
    'DONE' | Set-Content -Path $Log -Encoding UTF8
} catch {
    "$_" | Set-Content -Path $Log -Encoding UTF8
    exit 1
}
