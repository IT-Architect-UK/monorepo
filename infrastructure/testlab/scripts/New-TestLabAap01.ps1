#Requires -Version 7.2
<#
.SYNOPSIS
    Creates the AAP01 VM and starts its unattended RHEL 9 install.

.DESCRIPTION
    AAP01 is the lab's control node: Ansible runs there, and later Ansible
    Automation Platform. This script, run from a Windows PC:

      1. finds the RHEL 9 DVD and the AAP01 OEMDRV disc in the datastore's
         ISO folder, uploading either one given as a local file that is not
         there yet;
      2. creates AAP01 (4 vCPU, 16 GB, 120 GB thin disk, UEFI, VMXNET3 on the
         VLAN 8 port group, both discs attached);
      3. powers it on. The installer finds the kickstart on the OEMDRV disc and
         installs RHEL with no further input, then reboots.

    It never changes an existing VM: if AAP01 is already there it says so and
    stops. Your vCenter credential is asked for at run time and never saved.
    Use -WhatIf to see what would happen.

    Needs PowerShell 7.2+ and VCF PowerCLI:
        Install-Module VCF.PowerCLI -Scope CurrentUser -AllowClobber

    -AllowClobber is needed where Hyper-V's module is installed: both have
    Get-VM, New-VM and others. This script names the VMware ones in full
    (VMware.VimAutomation.Core\Get-VM), so it never calls Hyper-V's.

.EXAMPLE
    .\New-TestLabAap01.ps1 -Server vcenter.home.example -Datacenter Datacenter -Datastore datastore1 `
        -KickstartIso $HOME\Downloads\aap01-oemdrv.iso

    Uses the one RHEL 9 DVD already in the ISO folder and uploads the OEMDRV disc.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    # vCenter FQDN or IP.
    [Parameter(Mandatory)]
    [string] $Server,

    # Datacenter that holds the lab.
    [Parameter(Mandatory)]
    [string] $Datacenter,

    # Datastore for the VM and the ISO folder.
    [Parameter(Mandatory)]
    [string] $Datastore,

    # RHEL 9 DVD ISO: a file on this PC (uploaded if needed), or the name or
    # wildcard of one already in the datastore's ISO folder.
    [string] $RhelIso = 'rhel-9*-x86_64-dvd.iso',

    # AAP01 OEMDRV disc (built by infrastructure/testlab/aap01/make-kickstart-iso.py),
    # given the same way.
    [Parameter(Mandatory)]
    [string] $KickstartIso,

    # ISO library folder on the datastore (lab_iso_folder in lab.yml).
    [string] $IsoFolder = 'ISO',

    # VM name and size.
    [string] $Name = 'AAP01',
    [int] $NumCpu = 4,
    [int] $MemoryGB = 16,
    [int] $DiskGB = 120,

    # Port group for VLAN 8. Found by VLAN ID unless named.
    [int] $VlanId = 8,
    [string] $PortGroup,

    # Host to run on. Found automatically when the datacenter has only one.
    [string] $VMHost,

    # Accept vCenter's certificate even if this PC does not trust it yet.
    [switch] $SkipCertificateCheck
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Find-PortGroupByVlan {
    # Returns the one port group (standard or distributed) on the VLAN.
    param([object] $DatacenterView, [int] $Id)
    $found = @()
    foreach ($h in Get-View -ViewType HostSystem -SearchRoot $DatacenterView.MoRef -Property Name, Config.Network.Portgroup) {
        $found += @($h.Config.Network.Portgroup | Where-Object { $_.Spec.VlanId -eq $Id } |
            ForEach-Object { [pscustomobject]@{ Name = $_.Spec.Name; Distributed = $false } })
    }
    foreach ($pg in Get-View -ViewType DistributedVirtualPortgroup -SearchRoot $DatacenterView.MoRef -Property Name, Config.DefaultPortConfig) {
        $vlan = $pg.Config.DefaultPortConfig.Vlan
        if ($vlan.PSObject.Properties['VlanId'] -and $vlan.VlanId -is [int] -and $vlan.VlanId -eq $Id) {
            $found += [pscustomobject]@{ Name = $pg.Name; Distributed = $true }
        }
    }
    $found = @($found | Sort-Object Name -Unique)
    if ($found.Count -ne 1) {
        throw "Found $($found.Count) port groups on VLAN $Id ($($found.Name -join ', ')). Name the right one with -PortGroup."
    }
    $found[0]
}

if (-not (Get-Module -ListAvailable -Name VMware.VimAutomation.Core)) {
    throw 'PowerCLI is missing. Run: Install-Module VCF.PowerCLI -Scope CurrentUser -AllowClobber'
}
Import-Module VMware.VimAutomation.Core -Verbose:$false

$credential = Get-Credential -Message "vCenter account for $Server (used for this run only, never saved)"
if ($SkipCertificateCheck) {
    Set-PowerCLIConfiguration -InvalidCertificateAction Ignore -Scope Session -Confirm:$false -WhatIf:$false | Out-Null
}
$vi = Connect-VIServer -Server $Server -Credential $credential
try {
    $dc = Get-Datacenter -Name $Datacenter
    $ds = Get-Datastore -Name $Datastore -Location $dc

    if (VMware.VimAutomation.Core\Get-VM -Name $Name -Location $dc -ErrorAction SilentlyContinue) {
        Write-Host "$Name already exists; nothing changed." -ForegroundColor Yellow
        return
    }

    # -- 1. Checks: port group and host, before anything is changed ----------
    $dcView = Get-View $dc.Id -Property Name
    $network = if ($PortGroup) {
        [pscustomobject]@{ Name = $PortGroup; Distributed = [bool](Get-VDPortgroup -Name $PortGroup -ErrorAction SilentlyContinue) }
    } else {
        Find-PortGroupByVlan -DatacenterView $dcView -Id $VlanId
    }
    $targetHost = if ($VMHost) { VMware.VimAutomation.Core\Get-VMHost -Name $VMHost -Location $dc } else { @(VMware.VimAutomation.Core\Get-VMHost -Location $dc) }
    if (@($targetHost).Count -ne 1) {
        throw "Found $(@($targetHost).Count) hosts. Name the one for $Name with -VMHost."
    }

    # -- 2. ISOs -------------------------------------------------------------
    New-PSDrive -Name LabDs -PSProvider VimDatastore -Root '\' -Location $ds -Scope Script -WhatIf:$false | Out-Null
    try {
        if (-not (Test-Path "LabDs:\$IsoFolder") -and $PSCmdlet.ShouldProcess("[$Datastore]", "Create folder $IsoFolder")) {
            New-Item -Path "LabDs:\$IsoFolder" -ItemType Directory | Out-Null
        }
        $isoPaths = foreach ($iso in $RhelIso, $KickstartIso) {
            if (Test-Path -Path $iso -PathType Leaf) {
                # A file on this PC: upload it unless the same size is already
                # there. Small files (the OEMDRV disc) are always uploaded,
                # because a rebuilt disc is usually the same size.
                $local  = Get-Item -Path $iso
                $remote = Get-Item -Path "LabDs:\$IsoFolder\$($local.Name)" -ErrorAction SilentlyContinue
                if ($remote -and $remote.Length -eq $local.Length -and $local.Length -ge 100MB) {
                    Write-Host "ISO $($local.Name) is already on the datastore."
                } elseif ($PSCmdlet.ShouldProcess("[$Datastore] $IsoFolder", "Upload $($local.Name) ($([math]::Round($local.Length / 1GB, 2)) GB)")) {
                    Write-Host "Uploading $($local.Name)..."
                    Copy-DatastoreItem -Item $local.FullName -Destination "LabDs:\$IsoFolder\" -Force
                }
                $fileName = $local.Name
            } else {
                # A name or wildcard: it must match exactly one ISO in the folder.
                $pattern = Split-Path -Leaf $iso
                $match = @(Get-ChildItem -Path "LabDs:\$IsoFolder" -ErrorAction SilentlyContinue |
                    Where-Object { $_.Name -like $pattern })
                if ($match.Count -ne 1) {
                    throw "Expected one ISO matching '$iso' in [$Datastore] $IsoFolder, found $($match.Count). Give the exact file name or a local path."
                }
                if ($match[0].Length -lt 1GB) {
                    throw "$($match[0].Name) is only $([math]::Round($match[0].Length / 1MB)) MB. Is its upload still running?"
                }
                $fileName = $match[0].Name
                Write-Host "Using [$Datastore] $IsoFolder/$fileName"
            }
            "[$Datastore] $IsoFolder/$fileName"
        }
    } finally {
        Remove-PSDrive -Name LabDs -Scope Script -WhatIf:$false
    }
    $rhelPath, $ksPath = $isoPaths

    # -- 3. VM ---------------------------------------------------------------
    if (-not $PSCmdlet.ShouldProcess($Name, "Create VM ($NumCpu vCPU, $MemoryGB GB, $DiskGB GB) on $($network.Name) and start the RHEL install")) {
        return
    }
    $vmArgs = @{
        Name              = $Name
        VMHost            = $targetHost
        Datastore         = $ds
        NumCpu            = $NumCpu
        MemoryGB          = $MemoryGB
        DiskGB            = $DiskGB
        DiskStorageFormat = 'Thin'
        GuestId           = 'rhel9_64Guest'
        CD                = $true
    }
    if ($network.Distributed) { $vmArgs.Portgroup = Get-VDPortgroup -Name $network.Name } else { $vmArgs.NetworkName = $network.Name }
    $vm = VMware.VimAutomation.Core\New-VM @vmArgs

    # UEFI firmware, VMXNET3 network adapter and paravirtual SCSI: the modern
    # defaults RHEL 9 drives natively.
    $spec = [VMware.Vim.VirtualMachineConfigSpec]::new()
    $spec.Firmware = 'efi'
    $vm.ExtensionData.ReconfigVM($spec)
    Get-NetworkAdapter -VM $vm | Set-NetworkAdapter -Type Vmxnet3 -Confirm:$false | Out-Null
    Get-ScsiController -VM $vm | Set-ScsiController -Type ParaVirtual -Confirm:$false | Out-Null

    # The RHEL DVD boots the installer; the OEMDRV disc supplies the kickstart.
    Get-CDDrive -VM $vm | Set-CDDrive -IsoPath $rhelPath -StartConnected:$true -Confirm:$false | Out-Null
    New-CDDrive -VM $vm -IsoPath $ksPath -StartConnected | Out-Null

    VMware.VimAutomation.Core\Start-VM -VM $vm | Out-Null
    Write-Host "$Name is installing RHEL. It reboots when done (about 15 minutes)." -ForegroundColor Green
} finally {
    Disconnect-VIServer -Server $vi -Confirm:$false -WhatIf:$false
}
