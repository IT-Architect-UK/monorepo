<#
.SYNOPSIS
    Reads what the template tests check on a server made from the template.

.DESCRIPTION
    Only reads. The checks themselves are in tasks/test.yml.
#>
$ErrorActionPreference = 'Stop'

$system = Get-CimInstance -ClassName Win32_ComputerSystem
$tools = Get-Service -Name VMTools -ErrorAction SilentlyContinue
$toolsFile = Get-Item -Path "$env:ProgramFiles\VMware\VMware Tools\vmtoolsd.exe" -ErrorAction SilentlyContinue
$ipv6 = Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters' -Name DisabledComponents -ErrorAction SilentlyContinue
$winlogon = Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
$leftovers = @('C:\Windows\Temp\lab-firstlogon.ps1', 'C:\Windows\Temp\lab-stock.json', 'C:\Windows\Temp\lab-sysprep.ps1', 'C:\Windows.old' |
        Where-Object { Test-Path -Path $_ })
if ($winlogon.PSObject.Properties.Name -contains 'DefaultPassword') { $leftovers += 'the automatic logon password' }
if (Get-ScheduledTask -TaskName 'Lab Sysprep' -ErrorAction SilentlyContinue) { $leftovers += 'the Sysprep task' }
# The control node's certificate and rule of the build, besides this server's own.
$certificates = @(Get-ChildItem -Path 'Cert:\LocalMachine\My' | Where-Object FriendlyName -eq 'Lab WinRM (self-signed)')
if ($certificates.Count -gt 1) { $leftovers += 'the WinRM certificate of the build' }

# A desktop that Sysprep has broken shows as Explorer crashing at every sign-in.
$crashes = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'Application Error'; Id = 1000 } -ErrorAction SilentlyContinue |
        Where-Object { $_.Message -match 'explorer\.exe|ShellHost|ShellExperienceHost' })

@{
    Name           = $env:COMPUTERNAME
    Addresses      = @((Get-NetIPAddress -AddressFamily IPv4 | Where-Object IPAddress -ne '127.0.0.1').IPAddress)
    Ipv6Addresses  = @((Get-NetIPAddress -AddressFamily IPv6 -ErrorAction SilentlyContinue | Where-Object IPAddress -ne '::1').IPAddress | Where-Object { $_ })
    Ipv6Setting    = if ($ipv6) { [int] $ipv6.DisabledComponents } else { 0 }
    # Working ones only. Without the drivers of VMware Tools the first list is
    # empty and the second has Microsoft's basic adapter.
    NetworkCards   = @((Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object Status -eq 'Up').InterfaceDescription | Where-Object { $_ })
    DisplayCards   = @((Get-CimInstance -ClassName Win32_VideoController | Where-Object ConfigManagerErrorCode -eq 0).Name | Where-Object { $_ })
    Drives         = @(Get-Volume | Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' } | ForEach-Object { "$($_.DriveLetter):$($_.FileSystemLabel)" })
    DvdLetters     = @((Get-CimInstance -ClassName Win32_CDROMDrive).Drive)
    ToolsStatus    = "$($tools.Status)"
    ToolsVersion   = "$($toolsFile.VersionInfo.FileVersion)"
    RemoteDesktop  = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server').fDenyTSConnections -eq 0
    TimeZone       = (Get-TimeZone).Id
    Culture        = (Get-WinSystemLocale).Name
    PartOfDomain   = $system.PartOfDomain
    Leftovers      = $leftovers
    DesktopCrashes = $crashes.Count
} | ConvertTo-Json -Compress
