<#
.SYNOPSIS
    Turns the build server into something that can be cloned, then shuts it down.

.DESCRIPTION
    1. Removes what the build left behind: cached answer files, the automatic
       logon, the first-logon log.
    2. Runs Sysprep, which takes the server's identity out of Windows.
    3. Only when that worked, removes the lab's way in (the WinRM listener, its
       certificate and its firewall rule) and shuts down.

    The shutdown is the signal to the control node that all of it worked. If
    anything fails the server stays on, with WinRM as it was, and the reason is
    in C:\Windows\Temp\lab-sysprep.log.

    Runs as Administrator. Sysprep run as SYSTEM can leave Windows Server 2025
    with a black screen.
#>
param([Parameter(Mandatory)] [string] $BuildLogs)
$ErrorActionPreference = 'Stop'
$log = 'C:\Windows\Temp\lab-sysprep.log'

function Write-Log([string] $Message) {
    Add-Content -Path $log -Value "$(Get-Date -Format 'HH:mm:ss') $Message"
}

try {
    Set-Content -Path $log -Value "Sysprep as $([Security.Principal.WindowsIdentity]::GetCurrent().Name)"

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
    Write-Log 'Build traces removed.'

    # -- Sysprep ---------------------------------------------------------------
    # /quit instead of /shutdown, so the result can be checked first.
    $sysprep = 'C:\Windows\System32\Sysprep'
    $process = Start-Process -FilePath "$sysprep\sysprep.exe" -ArgumentList '/generalize /oobe /quit /quiet' -Wait -PassThru
    $state = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Setup\State').ImageState
    Write-Log "Sysprep ended with $($process.ExitCode), image state $state."
    if ($state -ne 'IMAGE_STATE_GENERALIZE_RESEAL_TO_OOBE') {
        $reasons = Get-Content -Path "$sysprep\Panther\setuperr.log" -Tail 15 -ErrorAction SilentlyContinue
        throw "Sysprep did not finish. $($reasons -join "`n")"
    }

    # -- The lab's way in ------------------------------------------------------
    # In the registry, because WinRM refuses changes while the network is public.
    # The key is really called "*+HTTPS".
    Remove-Item -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WSMAN\Listener\*+HTTPS' -Recurse -Force
    Get-ChildItem -Path 'Cert:\LocalMachine\My' | Where-Object FriendlyName -eq 'Lab WinRM (self-signed)' | Remove-Item
    Get-NetFirewallRule -Name 'Lab-WinRM-HTTPS-In' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    # Ansible's own notes on this script are in the last of these.
    $PSCommandPath, $log, "$env:USERPROFILE\.ansible_async" |
        Where-Object { Test-Path -Path $_ } | Remove-Item -Recurse -Force
    Stop-Computer -Force
}
catch {
    Write-Log "FAILED: $($_.Exception.Message)"
    exit 1
}
