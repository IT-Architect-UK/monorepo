<#
.SYNOPSIS
    Builds or removes the whole test lab from Windows.

.DESCRIPTION
    build      build everything, starting from an empty vCenter
    build aap  run only that phase of a lab that is already there
    check      only check that everything the lab needs is there
    watch      show the run that is going on the control node
    vpn        at home: set up the VPN that reaches the lab from outside
    vpn check  from outside: does it work?
    destroy    remove everything, the control node included

    The Linux and macOS twin is testlab.sh. Both only fetch uv, a small tool
    that brings the right Python and packages, and hand over to
    launcher\testlab.py, which does the work. Everything they fetch or save is
    in the .testlab folder of your user profile.

    Works in Windows PowerShell 5.1 and in PowerShell 7. Only vpn installs
    something, the WireGuard app, and only vpn needs administrator rights:
    Windows asks for them.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\testlab.ps1 build

    Also works where Windows does not allow scripts to run by default.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('build', 'check', 'watch', 'vpn', 'destroy')]
    [string] $Command,

    # With build: run only this phase, such as aap. launcher\testlab.py knows them all.
    # With vpn: check.
    [Parameter(Position = 1)]
    [string] $Phase
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # the progress bar makes 5.1 downloads crawl

if (-not $env:TESTLAB_HOME) { $env:TESTLAB_HOME = Join-Path $HOME '.testlab' }
$env:TESTLAB_COMMAND = 'testlab.ps1'

# -- Which build of uv this computer needs ------------------------------------
# Only PowerShell 7 can run elsewhere, and only there does $IsLinux exist.
$system = 'windows-x86_64'
$program = 'uv.exe'
if ($PSVersionTable.PSVersion.Major -ge 6 -and -not $IsWindows) {
    $architecture = @{ X64 = 'x86_64'; Arm64 = 'aarch64' }["$([Runtime.InteropServices.RuntimeInformation]::OSArchitecture)"]
    $system = '{0}-{1}' -f $(if ($IsMacOS) { 'macos' } else { 'linux' }), $architecture
    $program = 'uv'
}
$line = Get-Content (Join-Path $PSScriptRoot 'launcher/uv.txt') | Where-Object { $_ -like "$system *" }
# The whole command to see a run again, which works from any folder.
$shell = if ($program -eq 'uv') { 'pwsh' } else { 'powershell' }
$env:TESTLAB_WATCH = "$shell -ExecutionPolicy Bypass -File `"$PSCommandPath`" watch"
if (-not $line) { throw "There is no build of uv for $system in launcher/uv.txt." }
$null, $sha256, $url = $line -split ' '

# -- Fetch it once, and check it ----------------------------------------------
# Named after its checksum, so a new line in uv.txt fetches the new version.
$tools = Join-Path $env:TESTLAB_HOME 'tools'
$tool = Join-Path $tools "uv-$($sha256.Substring(0, 12))"
$uv = Join-Path $tool $program
if (-not (Test-Path $uv)) {
    Write-Host 'Fetching uv (about 20 MB, once)...'
    $work = Join-Path $tools ".fetch-$PID"
    New-Item -ItemType Directory -Force -Path $work, $tool | Out-Null
    try {
        # Windows PowerShell 5.1 may still offer only older TLS versions.
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $zip = Join-Path $work 'uv.zip'    # a Python package is a zip file
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
        if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha256) {
            throw 'The download of uv does not match its checksum.'
        }
        Expand-Archive -Path $zip -DestinationPath $work
        Move-Item -Path (Join-Path $work "uv-*.data/scripts/$program") -Destination $uv -Force
        if ($program -eq 'uv') { chmod 755 $uv }
    } finally {
        Remove-Item -Recurse -Force $work
    }
}

# uv reports progress on the error stream, which 5.1 must not take for a failure.
$ErrorActionPreference = 'Continue'
& $uv run --quiet --locked --script (Join-Path $PSScriptRoot 'launcher/testlab.py') @(@($Command, $Phase) -ne '')
exit $LASTEXITCODE
