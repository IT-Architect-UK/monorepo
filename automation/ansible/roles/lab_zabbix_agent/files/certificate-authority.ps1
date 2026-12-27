<#
.SYNOPSIS
    Checks of the lab's certificate authority, for Zabbix: one line of JSON.
.DESCRIPTION
    Run by the Zabbix agent, as the local system account, every ten minutes:

      ca_expires   when the CA's own certificate ends (Unix time)
      crl_expires  until when the published revocation list is good (Unix time)
      message      what went wrong, or empty

    Installed by roles/lab_zabbix_agent.
#>
param(
    [Parameter(Mandatory)] [string] $CaName,
    [Parameter(Mandatory)] [string] $CrlUrl
)
$ErrorActionPreference = 'Stop'
$answer = [ordered]@{ ca_expires = $null; crl_expires = $null }
$errors = [System.Collections.Generic.List[string]]::new()

function ConvertTo-UnixTime([datetime] $Time) { [DateTimeOffset]::new($Time.ToUniversalTime()).ToUnixTimeSeconds() }

# Windows PowerShell cannot read a revocation list, so this reads the one field
# it needs. The list is a tree of (type, length, value) entries. At the top of
# its signed part are a version, an algorithm, the CA's name, the time the list
# was made and the time the next one is due: the second time is the answer.
function Read-Entry([byte[]] $Data, [int] $Start) {
    $length = [int] $Data[$Start + 1]
    $value = $Start + 2
    if ($length -ge 0x80) {
        $bytes = $length -band 0x7F
        $length = 0
        for ($i = 0; $i -lt $bytes; $i++) { $length = $length * 256 + $Data[$value + $i] }
        $value += $bytes
    }
    [pscustomobject]@{ Type = $Data[$Start]; Value = $value; Length = $length; Next = $value + $length }
}

function Get-NextUpdate([byte[]] $Crl) {
    $signed = Read-Entry $Crl (Read-Entry $Crl 0).Value
    $times = 0
    for ($at = $signed.Value; $at -lt $signed.Next; $at = $entry.Next) {
        $entry = Read-Entry $Crl $at
        if ($entry.Type -notin 0x17, 0x18) { continue }   # UTCTime, GeneralizedTime
        $times++
        if ($times -lt 2) { continue }
        $text = [Text.Encoding]::ASCII.GetString($Crl, $entry.Value, $entry.Length)
        # Two digits for the year mean 1950 to 2049.
        if ($entry.Type -eq 0x17) { $text = $(if ([int] $text.Substring(0, 2) -lt 50) { '20' } else { '19' }) + $text }
        return [datetime]::ParseExact($text, "yyyyMMddHHmmss'Z'", [cultureinfo]::InvariantCulture,
            [Globalization.DateTimeStyles] 'AssumeUniversal, AdjustToUniversal')
    }
    throw 'the revocation list does not say when the next one is due'
}

try {
    $certificate = Get-ChildItem Cert:\LocalMachine\My |
        Where-Object { $_.Subject -match "^CN=$([regex]::Escape($CaName))(,|$)" } |
        Sort-Object NotAfter | Select-Object -Last 1
    if (-not $certificate) { throw "there is no certificate for $CaName on this server" }
    $answer.ca_expires = ConvertTo-UnixTime $certificate.NotAfter
} catch { $errors.Add("CA certificate: $($_.Exception.Message)") }

try {
    $answer.crl_expires = ConvertTo-UnixTime (Get-NextUpdate ([Net.WebClient]::new().DownloadData($CrlUrl)))
} catch { $errors.Add("revocation list: $($_.Exception.Message)") }

$answer.message = $errors -join '; '
$answer | ConvertTo-Json -Compress
