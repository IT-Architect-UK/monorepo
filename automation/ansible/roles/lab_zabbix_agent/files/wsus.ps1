<#
.SYNOPSIS
    Checks of Windows Server Update Services, for Zabbix: one line of JSON.
.DESCRIPTION
    Run by the Zabbix agent, as the local system account, every fifteen minutes:

      sync_result  how the last finished synchronisation ended (Succeeded, Failed...)
      sync_good    when the last good one finished (Unix time)
      failed       servers with an update that failed to install
      silent       servers that have not reported for three days
      message      what went wrong, or empty

    Installed by roles/lab_zabbix_agent.
#>
param(
    [Parameter(Mandatory)] [string] $Name,
    [Parameter(Mandatory)] [int] $Port
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$answer = [ordered]@{ sync_result = ''; sync_good = $null; failed = ''; silent = ''; message = '' }

try {
    $wsus = Get-WsusServer -Name $Name -PortNumber $Port -UseSsl

    # Newest first. One that is still running has no result yet.
    $history = @($wsus.GetSubscription().GetSynchronizationHistory() | Sort-Object StartTime -Descending |
        Where-Object { "$($_.Result)" -in 'Succeeded', 'Failed', 'Canceled' })
    if ($history) { $answer.sync_result = "$($history[0].Result)" }
    $good = $history | Where-Object { "$($_.Result)" -eq 'Succeeded' } | Select-Object -First 1
    # WSUS gives its times in UTC, without saying so.
    if ($good) { $answer.sync_good = [DateTimeOffset]::new([datetime]::SpecifyKind($good.EndTime, 'Utc')).ToUnixTimeSeconds() }

    $servers = @($wsus.GetComputerTargets())
    $short = { ($_.FullDomainName -split '\.')[0] }
    $answer.failed = @($servers | Where-Object { $_.GetUpdateInstallationSummary().FailedCount -gt 0 } | ForEach-Object $short) -join ', '
    $answer.silent = @($servers | Where-Object { $_.LastReportedStatusTime -lt [datetime]::UtcNow.AddDays(-3) } | ForEach-Object $short) -join ', '
} catch { $answer.message = $_.Exception.Message }

$answer | ConvertTo-Json -Compress
