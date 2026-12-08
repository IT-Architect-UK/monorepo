<#
.SYNOPSIS
    Writes checksums.sha256 for the test lab seed store.

.DESCRIPTION
    Hashes every file under the seed store root (except the manifest itself)
    and writes one line per file in the same format as Linux sha256sum:

        <sha256 in lower case>  <path relative to the root, forward slashes>

    The lab refuses any file that is missing from this manifest or does not
    match its hash, so run this script every time you add or replace a file
    in the seed store.

    NAS housekeeping folders (Synology @eaDir and #recycle) and desktop
    clutter (Thumbs.db, .DS_Store) are skipped.

.PARAMETER Path
    The seed store root, for example \\nas\testlab-seed.

.EXAMPLE
    .\New-SeedManifest.ps1 -Path \\nas\testlab-seed
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateScript({ Test-Path -Path $_ -PathType Container })]
    [string] $Path
)

$ErrorActionPreference = 'Stop'

$root         = (Resolve-Path -Path $Path).ProviderPath.TrimEnd('\', '/')
$manifestPath = Join-Path -Path $root -ChildPath 'checksums.sha256'

# Anything under a folder named @... or #recycle is NAS metadata, not a seed file.
$skipFolder = '[\\/](@[^\\/]*|#recycle)[\\/]'
$skipFile   = @('Thumbs.db', '.DS_Store')

$files = Get-ChildItem -Path $root -Recurse -File |
    Where-Object {
        $_.FullName -ne $manifestPath -and
        $_.Name -notin $skipFile -and
        $_.FullName.Substring($root.Length) -notmatch $skipFolder
    } |
    Sort-Object -Property FullName

$lines = foreach ($file in $files) {
    $relative = $file.FullName.Substring($root.Length + 1).Replace('\', '/')
    Write-Host "Hashing $relative"
    $hash = (Get-FileHash -Path $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    '{0}  {1}' -f $hash, $relative
}

# ASCII with LF line endings, so the manifest reads the same on every platform.
[System.IO.File]::WriteAllText($manifestPath, (($lines -join "`n") + "`n"), [System.Text.Encoding]::ASCII)
Write-Host "Wrote $($files.Count) entries to $manifestPath"
