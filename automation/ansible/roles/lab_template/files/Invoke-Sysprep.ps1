<#
.SYNOPSIS
    Takes the build server's identity out of Windows, so that it can be cloned.

.DESCRIPTION
    1. Removes what the build left behind: cached answer files, the automatic
       logon, the first-logon log, the C:\Windows.old that Setup makes even on an
       empty disk.
    2. Removes the lab's way in: the WinRM listener, its certificate and its
       firewall rule.
    3. Runs Sysprep and checks its result.

    Sysprep takes the network adapter and the Administrator password away while
    Windows keeps running, so nothing can sign in to ask how it went. The script
    therefore reports each step to vCenter, through VMware Tools, as the VM
    setting named in $setting. The control node reads it there, and shuts the
    server down when it starts with DONE. FAILED is followed by the reason.

    Runs on the desktop of Administrator, from the scheduled task that
    tasks/generalize.yml makes. Sysprep removes that account's apps, which
    Windows refuses (0x80073d19, "a user was logged off") when the account is
    only signed in over WinRM. Run as SYSTEM, it can leave Windows Server 2025
    with a black screen.
#>
param(
    [Parameter(Mandatory)] [string] $BuildLogs,
    [Parameter(Mandatory)] [string] $TaskName,
    # Seconds Sysprep gets.
    [Parameter(Mandatory)] [int] $Timeout
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$setting = 'guestinfo.lab.sysprep'
$tools = "$env:ProgramFiles\VMware\VMware Tools\vmtoolsd.exe"
$sysprep = 'C:\Windows\System32\Sysprep'

function Send-Report([string] $Message) {
    # One line, without the characters that would break the quoted command.
    $text = ($Message -replace '"', "'" -replace '\s+', ' ').Trim()
    $text = $text.Substring(0, [Math]::Min($text.Length, 3000)).TrimEnd('\')
    # Not "& $tools": PowerShell would ask its own window for the output, and
    # Sysprep may have removed the app that window belongs to (Windows Terminal).
    $start = [Diagnostics.ProcessStartInfo]::new($tools, "--cmd `"info-set $setting $text`"")
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { throw "VMware Tools could not report to vCenter (exit code $($process.ExitCode))." }
}

try {
    Send-Report "Started as $([Security.Principal.WindowsIdentity]::GetCurrent().Name)"

    # -- What the build left behind --------------------------------------------
    # A cached answer file would be used again in place of each clone's own.
    'C:\Windows\Panther\unattend.xml', 'C:\Windows\Panther\Unattend', 'C:\Windows\System32\Sysprep\unattend.xml',
    'C:\Windows\Temp\lab-firstlogon.log', 'C:\Windows\Temp\lab-firstlogon.ps1' |
        Where-Object { Test-Path -Path $_ } | Remove-Item -Recurse -Force
    Remove-ItemProperty -Path 'HKLM:\SYSTEM\Setup' -Name UnattendFile -ErrorAction SilentlyContinue
    'AutoAdminLogon', 'DefaultPassword', 'AutoLogonCount' | ForEach-Object {
        Remove-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' -Name $_ -ErrorAction SilentlyContinue
    }
    # The build log stays, under a name that no clone's own log takes.
    Remove-Item -Path "$BuildLogs\stock.json" -Force -ErrorAction SilentlyContinue
    if (Test-Path -Path "$BuildLogs\firstlogon.log") {
        Move-Item -Path "$BuildLogs\firstlogon.log" -Destination "$BuildLogs\template.log" -Force
    }
    # Setup owns this folder, so it takes a change of owner and rights first.
    $old = 'C:\Windows.old'
    if (Test-Path -Path $old) {
        takeown.exe /F $old /A /R /SKIPSL /D Y | Out-Null
        icacls.exe $old /grant '*S-1-5-32-544:(OI)(CI)F' /T /C /L /Q | Out-Null
        cmd.exe /c rd /s /q $old
        if (Test-Path -Path $old) { throw "$old could not be removed." }
    }

    # -- The lab's way in ------------------------------------------------------
    # In the registry, because WinRM refuses changes while the network is public.
    # The key is really called "*+HTTPS".
    Remove-Item -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WSMAN\Listener\*+HTTPS' -Recurse -Force
    Get-ChildItem -Path 'Cert:\LocalMachine\My' | Where-Object FriendlyName -eq 'Lab WinRM (self-signed)' | Remove-Item
    Get-NetFirewallRule -Name 'Lab-WinRM-HTTPS-In' -ErrorAction SilentlyContinue | Remove-NetFirewallRule

    # -- Sysprep ---------------------------------------------------------------
    Send-Report 'Sysprep is running'
    # /quit instead of /shutdown, so the result can be checked first. Not
    # Start-Process -Wait, which also waits for everything Sysprep starts.
    $process = Start-Process -FilePath "$sysprep\sysprep.exe" -ArgumentList '/generalize /oobe /quit /quiet' -PassThru
    $ended = $process.WaitForExit($Timeout * 1000)
    $state = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Setup\State').ImageState
    if (-not $ended) { throw "Sysprep was still running after $Timeout seconds, image state $state." }
    if ($state -ne 'IMAGE_STATE_GENERALIZE_RESEAL_TO_OOBE') { throw "Sysprep ended with image state $state." }
    Send-Report 'DONE'
}
catch {
    $reason = $_.Exception.Message
    # The end of Sysprep's own logs: errors first, then the last steps.
    $logs = foreach ($name in 'setuperr.log', 'setupact.log') {
        "$name`: $((Get-Content -Path "$sysprep\Panther\$name" -Tail 8 -ErrorAction SilentlyContinue) -join ' | ')"
    }
    Send-Report "FAILED: $reason $($logs -join ' ')"
    exit 1
}

# This script and its task. After the report, so that nothing here can change it.
# The test server is checked for both.
Remove-Item -Path $PSCommandPath -Force -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
