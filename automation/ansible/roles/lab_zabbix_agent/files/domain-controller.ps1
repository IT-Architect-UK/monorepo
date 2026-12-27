<#
.SYNOPSIS
    Checks of a domain controller, for Zabbix: one line of JSON.
.DESCRIPTION
    Run by the Zabbix agent, as the local system account, every five minutes:

      replication_failures  copies whose last attempt from another DC failed
      replication_age       seconds since the copy that has waited longest was updated
      dns_inside            1 if this server's DNS finds the domain's controllers
      dns_outside           1 if it finds a name outside the lab
      sysvol                1 if SYSVOL can be read and its replication is normal
      message               what went wrong, or empty

    A check that cannot run counts as failed. Installed by roles/lab_zabbix_agent.
#>
param(
    [Parameter(Mandatory)] [string] $Domain,
    [Parameter(Mandatory)] [string] $OutsideName
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$answer = [ordered]@{ replication_failures = 1; replication_age = $null; dns_inside = 0; dns_outside = 0; sysvol = 0 }
$errors = [System.Collections.Generic.List[string]]::new()

try {
    # One entry for each partner and each part of the directory. Empty on a
    # domain's only controller.
    $copies = @(Get-ADReplicationPartnerMetadata -Target $env:COMPUTERNAME -Partition *)
    $failing = @($copies | Where-Object { $_.LastReplicationResult -ne 0 })
    foreach ($copy in $failing) {
        $partner = ($copy.Partner -split ',')[1] -replace '^CN='
        $errors.Add("replication of $($copy.Partition) from $partner failed with error $($copy.LastReplicationResult)")
    }
    $answer.replication_failures = $failing.Count
    $oldest = $copies.LastReplicationSuccess | Where-Object { $_ } | Sort-Object | Select-Object -First 1
    $answer.replication_age = if ($oldest) { [int] ((Get-Date) - $oldest).TotalSeconds } else { 0 }
} catch { $errors.Add("replication: $($_.Exception.Message)") }

try {
    [void] (Resolve-DnsName -Name "_ldap._tcp.dc._msdcs.$Domain" -Type SRV -Server 127.0.0.1 -DnsOnly)
    $answer.dns_inside = 1
} catch { $errors.Add("DNS inside: $($_.Exception.Message)") }

try {
    [void] (Resolve-DnsName -Name $OutsideName -Type A -Server 127.0.0.1 -DnsOnly)
    $answer.dns_outside = 1
} catch { $errors.Add("DNS outside: $($_.Exception.Message)") }

try {
    [void] (Get-ChildItem -Path "\\$env:COMPUTERNAME\SYSVOL\$Domain\Policies")
    $folder = Get-CimInstance -Namespace root/MicrosoftDFS -ClassName DfsrReplicatedFolderInfo `
        -Filter "ReplicatedFolderName = 'SYSVOL Share'"
    # 4 is "normal". Without a second domain controller there is nothing to copy.
    if ($folder -and $folder.State -ne 4) { throw "its replication is in state $($folder.State), not 4 (normal)" }
    $answer.sysvol = 1
} catch { $errors.Add("SYSVOL: $($_.Exception.Message)") }

$answer.message = $errors -join '; '
$answer | ConvertTo-Json -Compress
