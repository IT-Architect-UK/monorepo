<#
.SYNOPSIS
    Describes how this Windows server is set up, as JSON.

.DESCRIPTION
    Lists everything that could count as customisation, one line per item:

      policy     registry values under the Policies keys (what a GPO writes)
      security   account, audit and registry security options, and user rights
      audit      the advanced audit policy
      firewall   rules, and the settings of each profile
      service    start type, account and program of every service
      feature    installed roles and features

    The template build runs it twice: on Windows as Setup leaves it, and on a
    server made from the finished template. The two lists are then compared.
    It only reads. Works in Windows PowerShell 5.1, on Server Core too.

    Left out, because they differ between two servers that are set up alike:
    rules and services that Windows makes for each user who signs in, and the
    server's own security ID (shown as <server>).

.OUTPUTS
    {"MachineSid": "S-1-5-21-...", "Items": {"service: W32Time": "Manual | ...", ...}}
#>
$ErrorActionPreference = 'Stop'

$items = @{}
$administrator = Get-CimInstance -ClassName Win32_UserAccount -Filter "LocalAccount = TRUE AND SID LIKE 'S-1-5-21-%-500'"
$machineSid = $administrator.SID -replace '-500$'

function ConvertTo-Text($Value) {
    # Several values, such as a list or bytes, on one line.
    (@($Value) -join ',').Replace($machineSid, '<server>')
}

# -- Policy registry keys ------------------------------------------------------
$policyKeys = 'HKLM:\SOFTWARE\Policies', 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies',
    'HKCU:\SOFTWARE\Policies', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies'
foreach ($root in $policyKeys | Where-Object { Test-Path -Path $_ }) {
    foreach ($key in @(Get-Item -Path $root) + @(Get-ChildItem -Path $root -Recurse)) {
        foreach ($name in $key.GetValueNames()) {
            $value = $key.GetValue($name, $null, 'DoNotExpandEnvironmentNames')
            $items["policy: $($key.Name)\$name"] = "$($key.GetValueKind($name)) $(ConvertTo-Text $value)"
        }
    }
}

# -- Security policy -----------------------------------------------------------
$file = Join-Path -Path $env:TEMP -ChildPath 'lab-security.inf'
secedit.exe /export /cfg $file /quiet | Out-Null
if (-not (Test-Path -Path $file)) { throw 'secedit could not export the security policy.' }
$section = ''
foreach ($line in Get-Content -Path $file) {
    if ($line -match '^\[(.+)\]$') { $section = $Matches[1]; continue }
    if ($section -in 'Unicode', 'Version' -or $line -notmatch '^(.+?)\s*=\s*(.*)$') { continue }
    $name, $value = $Matches[1], $Matches[2]
    # User rights list their accounts in no fixed order.
    if ($section -eq 'Privilege Rights') { $value = $value -split ',' | Sort-Object }
    $items["security: $section\$name"] = ConvertTo-Text $value
}
Remove-Item -Path $file

# -- Audit policy --------------------------------------------------------------
# By GUID, because the names are translated.
foreach ($row in auditpol.exe /get /category:* /r | Where-Object { $_ } | ConvertFrom-Csv) {
    $items["audit: $($row.Subcategory) $($row.'Subcategory GUID')"] = $row.'Inclusion Setting'
}

# -- Windows Firewall ----------------------------------------------------------
$firewall = 'HKLM:\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy'
$rules = Get-Item -Path "$firewall\FirewallRules"
foreach ($name in $rules.GetValueNames()) {
    $rule = "$($rules.GetValue($name))"
    # LUOwn: made for one user. AppPkgId: made when an app is set up for a user.
    if ($rule -notmatch '\|(LUOwn|AppPkgId)=') { $items["firewall: $name"] = $rule }
}
foreach ($fwProfile in 'DomainProfile', 'StandardProfile', 'PublicProfile') {
    foreach ($key in @(Get-Item -Path "$firewall\$fwProfile") + @(Get-ChildItem -Path "$firewall\$fwProfile" -Recurse)) {
        foreach ($name in $key.GetValueNames()) {
            $items["firewall: $($key.Name -replace '^.*\\FirewallPolicy\\')\$name"] = ConvertTo-Text $key.GetValue($name)
        }
    }
}

# -- Services ------------------------------------------------------------------
# A service made for one user has that sign-in's number at the end of its name.
foreach ($service in Get-CimInstance -ClassName Win32_Service | Where-Object Name -notmatch '_[0-9a-f]{4,}$') {
    $delayed = if ($service.DelayedAutoStart) { ' (delayed)' }
    $items["service: $($service.Name)"] = "$($service.StartMode)$delayed | $($service.StartName) | $($service.PathName)"
}

# -- Roles and features --------------------------------------------------------
foreach ($feature in Get-WindowsFeature | Where-Object Installed) {
    $items["feature: $($feature.Name)"] = 'Installed'
}

@{ MachineSid = $machineSid; Items = $items } | ConvertTo-Json -Depth 3 -Compress
