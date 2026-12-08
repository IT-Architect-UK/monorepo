#Requires -Version 7.2
<#
.SYNOPSIS
    Prepares vCenter for the test lab: service account, roles, folders, tag
    and least-privilege permissions. Safe to run again at any time.

.DESCRIPTION
    Run once, as a vCenter administrator, before the first testlab-create.yml.
    Every step checks what is already there and changes only what is missing
    or different, so a second run reports "OK" throughout.

    What it sets up:

      1. SSO user <UserName>@<SsoDomain>, the account Ansible runs as.
      2. Three roles:
           TestLab Automation  everything the lab does to its own objects
           TestLab Tags        attach tags (granted globally: tags are global)
           TestLab Resource    place new VMs on the host or cluster
      3. The VM folder <LabFolder>, the folder ISO library on the datastore,
         and the tag category and tag that mark lab objects.
      4. Permissions for the account, only on the lab's own objects:
           datacenter        Read-only           not propagated
           lab VM folder     TestLab Automation  propagated
           datastore         TestLab Automation  not propagated
           both port groups  TestLab Automation  not propagated
           host or cluster   TestLab Resource    propagated (holds one privilege)
           global            TestLab Tags        propagated (holds one privilege)

    Your administrator credential is asked for at run time, used for this run
    only and never saved. Use -WhatIf to see what would change.

    Needs PowerShell 7.2+, VCF PowerCLI and the VMware.vSphere.SsoAdmin module:
        Install-Module VCF.PowerCLI, VMware.vSphere.SsoAdmin -Scope CurrentUser

.EXAMPLE
    ./Initialize-TestLabVCenter.ps1 -Server vcenter.home.example -Datacenter Datacenter -Datastore datastore1 -WhatIf

    Shows what would change, and changes nothing.

.EXAMPLE
    ./Initialize-TestLabVCenter.ps1 -Server vcenter.home.example -Datacenter Datacenter -Datastore datastore1 -SsoDomain example.local

    Sets everything up for vc-testlab-svc@example.local.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    # vCenter FQDN or IP.
    [Parameter(Mandatory)]
    [string] $Server,

    # Datacenter that holds the lab.
    [Parameter(Mandatory)]
    [string] $Datacenter,

    # Datastore for lab VMs and the ISO library.
    [Parameter(Mandatory)]
    [string] $Datastore,

    # vCenter SSO domain of the service account.
    [string] $SsoDomain = 'vsphere.local',

    # Service account user name (without the domain).
    [string] $UserName = 'vc-testlab-svc',

    # Lab VM folder (lab_vcenter_folder in lab.yml).
    [string] $LabFolder = 'TestLab',

    # ISO library folder on the datastore (lab_iso_folder in lab.yml).
    [string] $IsoFolder = 'ISO',

    # Tag category and tag that mark lab objects (lab.yml).
    [string] $TagCategory = 'lab-managed',
    [string] $Tag = 'testlab',

    # VLAN IDs of the two lab networks. The port groups are found by VLAN ID
    # unless named explicitly with -ResourcePortGroup / -ServersPortGroup.
    [int] $ResourceVlanId = 8,
    [int] $ServersVlanId = 9,
    [string] $ResourcePortGroup,
    [string] $ServersPortGroup,

    # Cluster, or standalone host, that runs the lab VMs. Found automatically
    # when the datacenter holds only one.
    [string] $ComputeResource,

    # Accept vCenter's certificate even if this PC does not trust it yet.
    [switch] $SkipCertificateCheck
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# -- Role definitions ----------------------------------------------------------
# Privilege IDs as vCenter names them; a trailing * takes the whole group.
$roleDefinitions = [ordered]@{
    'TestLab Automation' = @(
        'Datastore.AllocateSpace'                         # VM disks
        'Datastore.Browse'                                # read the ISO library
        'Datastore.FileManagement'                        # build media files
        'Folder.Create'                                   # subfolders inside the lab folder
        'Folder.Delete'
        'Network.Assign'                                  # connect VMs to lab port groups
        'InventoryService.Tagging.AttachTag'              # tag lab VMs...
        'InventoryService.Tagging.ObjectAttachable'       # ...on lab objects only
        'VirtualMachine.Config.*'                         # hardware, disks, notes
        'VirtualMachine.Inventory.*'                      # create, register, remove
        'VirtualMachine.GuestOperations.*'                # checks inside the guest
        'VirtualMachine.Interact.PowerOn'
        'VirtualMachine.Interact.PowerOff'
        'VirtualMachine.Interact.Reset'
        'VirtualMachine.Interact.ConsoleInteract'         # boot keystrokes
        'VirtualMachine.Interact.SetCDMedia'
        'VirtualMachine.Interact.DeviceConnection'
        'VirtualMachine.Interact.GuestControl'            # guest OS management by VIX API
        'VirtualMachine.Provisioning.Clone'
        'VirtualMachine.Provisioning.CloneTemplate'
        'VirtualMachine.Provisioning.DeployTemplate'
        'VirtualMachine.Provisioning.MarkAsTemplate'
        'VirtualMachine.Provisioning.MarkAsVM'
        'VirtualMachine.Provisioning.Customize'
    )
    'TestLab Tags'       = @('InventoryService.Tagging.AttachTag')
    'TestLab Resource'   = @('Resource.AssignVMToPool')
}

# -- Helpers -------------------------------------------------------------------
$results = [System.Collections.Generic.List[object]]::new()

function Add-Result {
    # Records one line for the summary at the end.
    param([string] $Item, [string] $Status, [string] $Detail = '')
    $results.Add([pscustomobject]@{ Item = $Item; Status = $Status; Detail = $Detail })
    Write-Verbose "$Item - $Status $Detail"
}

function Resolve-Privilege {
    # Expands a list of privilege IDs (with optional trailing *) against the
    # privileges this vCenter actually has. Unknown IDs stop the script.
    param([string[]] $Pattern, [object[]] $Available)
    foreach ($p in $Pattern) {
        $found = @($Available | Where-Object { $_.Id -like $p })
        if ($found.Count -eq 0) { throw "vCenter has no privilege matching '$p'." }
        $found
    }
}

function Find-NetworkByVlan {
    # Returns the name of the one port group (standard or distributed) in the
    # datacenter that carries the given VLAN ID.
    param([object] $DatacenterView, [int] $VlanId)
    $names = @()
    foreach ($h in Get-View -ViewType HostSystem -SearchRoot $DatacenterView.MoRef -Property Name, Config.Network.Portgroup) {
        $names += @($h.Config.Network.Portgroup | Where-Object { $_.Spec.VlanId -eq $VlanId } | ForEach-Object { $_.Spec.Name })
    }
    foreach ($pg in Get-View -ViewType DistributedVirtualPortgroup -SearchRoot $DatacenterView.MoRef -Property Name, Config.DefaultPortConfig) {
        $vlan = $pg.Config.DefaultPortConfig.Vlan
        if ($vlan.PSObject.Properties['VlanId'] -and $vlan.VlanId -is [int] -and $vlan.VlanId -eq $VlanId) { $names += $pg.Name }
    }
    $names = @($names | Sort-Object -Unique)
    if ($names.Count -ne 1) {
        throw "Found $($names.Count) port groups on VLAN $VlanId ($($names -join ', ')). Name the right one with -ResourcePortGroup or -ServersPortGroup."
    }
    $names[0]
}

function Get-EntityView {
    # Finds exactly one inventory object of a type by name inside the datacenter.
    param([string] $ViewType, [string] $Name, [object] $DatacenterView)
    $filter = @{ Name = '^' + [regex]::Escape($Name) + '$' }
    $found = @(Get-View -ViewType $ViewType -SearchRoot $DatacenterView.MoRef -Filter $filter -Property Name)
    if ($found.Count -ne 1) { throw "Expected one $ViewType named '$Name' in $($DatacenterView.Name), found $($found.Count)." }
    $found[0]
}

function Grant-LabPermission {
    # Grants Role to the lab account on one object, unless it already has
    # exactly that grant. Any other grant for the account on that object is
    # replaced; grants for other users are never touched.
    [CmdletBinding(SupportsShouldProcess)]
    param([string] $Label, [object] $EntityView, [object] $Role, [bool] $Propagate)
    $current = @($authManager.RetrieveEntityPermissions($EntityView.MoRef, $false) |
        Where-Object { $_.Principal -eq $principal })
    if ($current.Count -eq 1 -and $current[0].RoleId -eq $Role.RoleId -and $current[0].Propagate -eq $Propagate) {
        Add-Result "Permission: $Label" 'OK' "$($Role.Name)"
        return
    }
    $what = "$($Role.Name), propagate $Propagate"
    if ($PSCmdlet.ShouldProcess("$Label ($($EntityView.Name))", "Grant $principal $what")) {
        $permission = [VMware.Vim.Permission]::new()
        $permission.Principal = $principal
        $permission.Group = $false
        $permission.RoleId = $Role.RoleId
        $permission.Propagate = $Propagate
        $authManager.SetEntityPermissions($EntityView.MoRef, @($permission))
        Add-Result "Permission: $Label" ($current.Count ? 'Updated' : 'Created') $what
    } else {
        Add-Result "Permission: $Label" 'Would set' $what
    }
}

# -- Modules -------------------------------------------------------------------
foreach ($module in 'VMware.VimAutomation.Core', 'VMware.vSphere.SsoAdmin') {
    if (-not (Get-Module -ListAvailable -Name $module)) {
        throw "Module $module is missing. Run: Install-Module VCF.PowerCLI, VMware.vSphere.SsoAdmin -Scope CurrentUser"
    }
    Import-Module $module -Verbose:$false
}

$userUpn   = "$UserName@$SsoDomain"
$principal = "$($SsoDomain.ToUpperInvariant())\$UserName"

# -- Connect -------------------------------------------------------------------
$credential = Get-Credential -Message "vCenter SSO administrator for $Server (used for this run only, never saved)"
$certSkip = @{}
if ($SkipCertificateCheck) {
    Set-PowerCLIConfiguration -InvalidCertificateAction Ignore -Scope Session -Confirm:$false -WhatIf:$false | Out-Null
    $certSkip = @{ SkipCertificateCheck = $true }
}

$vi  = Connect-VIServer -Server $Server -Credential $credential
$sso = Connect-SsoAdminServer -Server $Server -User $credential.UserName -Password $credential.GetNetworkCredential().Password @certSkip
try {
    $authManager = Get-View AuthorizationManager
    $dcView = Get-View -ViewType Datacenter -Filter @{ Name = '^' + [regex]::Escape($Datacenter) + '$' }
    if (-not $dcView) { throw "Datacenter '$Datacenter' not found." }

    # -- 1. Service account ----------------------------------------------------
    if (Get-SsoPersonUser -Name $UserName -Domain $SsoDomain -Server $sso | Where-Object Name -eq $UserName) {
        Add-Result "Account $userUpn" 'OK'
    } elseif ($PSCmdlet.ShouldProcess($userUpn, 'Create SSO user')) {
        $password = Read-Host -AsSecureString "Password for $userUpn (generate it in Bitwarden first)"
        New-SsoPersonUser -Server $sso -UserName $UserName -Password ([System.Net.NetworkCredential]::new('', $password).Password) `
            -Description 'Test lab automation (Ansible). Least privilege; see infrastructure/testlab.' | Out-Null
        Add-Result "Account $userUpn" 'Created'
    } else {
        Add-Result "Account $userUpn" 'Would create'
    }

    # -- 2. Roles --------------------------------------------------------------
    $allPrivileges = Get-VIPrivilege -PrivilegeItem
    $roles = @{}
    foreach ($roleName in $roleDefinitions.Keys) {
        $want = @(Resolve-Privilege -Pattern $roleDefinitions[$roleName] -Available $allPrivileges | Sort-Object Id -Unique)
        $role = Get-VIRole -Name $roleName -ErrorAction SilentlyContinue
        if (-not $role) {
            if ($PSCmdlet.ShouldProcess($roleName, "Create role with $($want.Count) privileges")) {
                $role = New-VIRole -Name $roleName -Privilege $want
                Add-Result "Role $roleName" 'Created' "$($want.Count) privileges"
            } else {
                Add-Result "Role $roleName" 'Would create' "$($want.Count) privileges"
            }
        } else {
            # System.* privileges are added by vCenter to every role; leave them.
            $have   = @($role.PrivilegeList | Where-Object { $_ -notlike 'System.*' })
            $add    = @($want | Where-Object { $_.Id -notin $have })
            $remove = @($have | Where-Object { $_ -notin $want.Id })
            if ($add.Count -eq 0 -and $remove.Count -eq 0) {
                Add-Result "Role $roleName" 'OK' "$($want.Count) privileges"
            } elseif ($PSCmdlet.ShouldProcess($roleName, "Add $($add.Count), remove $($remove.Count) privileges")) {
                if ($add)    { $role = Set-VIRole -Role $role -AddPrivilege $add }
                if ($remove) { $role = Set-VIRole -Role $role -RemovePrivilege (Get-VIPrivilege -Id $remove) }
                Add-Result "Role $roleName" 'Updated' "+$($add.Count) -$($remove.Count)"
            } else {
                Add-Result "Role $roleName" 'Would update' "+$($add.Count) -$($remove.Count)"
            }
        }
        if ($role) { $roles[$roleName] = [pscustomobject]@{ Name = $roleName; RoleId = $role.ExtensionData.RoleId } }
    }
    $readOnly = [pscustomobject]@{ Name = 'Read-only'; RoleId = (Get-VIRole -Name ReadOnly).ExtensionData.RoleId }

    # -- 3. Folders and tag ----------------------------------------------------
    $vmRoot = Get-View $dcView.VmFolder -Property Name, ChildEntity
    $labFolderView = Get-View -ViewType Folder -SearchRoot $vmRoot.MoRef -Filter @{ Name = '^' + [regex]::Escape($LabFolder) + '$' } -Property Name, Parent |
        Where-Object { $_.Parent.Value -eq $vmRoot.MoRef.Value }
    if ($labFolderView) {
        Add-Result "VM folder $LabFolder" 'OK'
    } elseif ($PSCmdlet.ShouldProcess("$Datacenter/vm", "Create VM folder $LabFolder")) {
        $labFolderView = Get-View ($vmRoot.CreateFolder($LabFolder)) -Property Name, Parent
        Add-Result "VM folder $LabFolder" 'Created'
    } else {
        Add-Result "VM folder $LabFolder" 'Would create'
    }

    $datastoreView = Get-EntityView -ViewType Datastore -Name $Datastore -DatacenterView $dcView
    $dsObject = Get-VIObjectByVIView -VIView $datastoreView
    New-PSDrive -Name TestLabDs -PSProvider VimDatastore -Root '\' -Location $dsObject -Scope Script -WhatIf:$false | Out-Null
    try {
        if (Test-Path "TestLabDs:\$IsoFolder") {
            Add-Result "ISO folder [$Datastore] $IsoFolder" 'OK'
        } elseif ($PSCmdlet.ShouldProcess("[$Datastore]", "Create folder $IsoFolder")) {
            New-Item -Path "TestLabDs:\$IsoFolder" -ItemType Directory | Out-Null
            Add-Result "ISO folder [$Datastore] $IsoFolder" 'Created'
        } else {
            Add-Result "ISO folder [$Datastore] $IsoFolder" 'Would create'
        }
    } finally {
        Remove-PSDrive -Name TestLabDs -Scope Script -WhatIf:$false
    }

    $category = Get-TagCategory -Name $TagCategory -ErrorAction SilentlyContinue
    if ($category) {
        Add-Result "Tag category $TagCategory" 'OK'
    } elseif ($PSCmdlet.ShouldProcess($TagCategory, 'Create tag category')) {
        $category = New-TagCategory -Name $TagCategory -Cardinality Multiple -EntityType VirtualMachine, Folder `
            -Description 'Objects created and owned by the test lab automation'
        Add-Result "Tag category $TagCategory" 'Created'
    } else {
        Add-Result "Tag category $TagCategory" 'Would create'
    }

    $labTag = if ($category) { Get-Tag -Name $Tag -Category $category -ErrorAction SilentlyContinue }
    if ($labTag) {
        Add-Result "Tag $Tag" 'OK'
    } elseif ($category -and $PSCmdlet.ShouldProcess($Tag, 'Create tag')) {
        $labTag = New-Tag -Name $Tag -Category $category -Description 'Created by the test lab automation. testlab-destroy.yml removes tagged objects.'
        Add-Result "Tag $Tag" 'Created'
    } else {
        Add-Result "Tag $Tag" 'Would create'
    }

    if ($labFolderView -and $labTag) {
        $folderObject = Get-VIObjectByVIView -VIView $labFolderView
        if (Get-TagAssignment -Entity $folderObject -Category $category | Where-Object { $_.Tag.Name -eq $Tag }) {
            Add-Result "Tag on $LabFolder" 'OK'
        } elseif ($PSCmdlet.ShouldProcess($LabFolder, "Assign tag $Tag")) {
            New-TagAssignment -Tag $labTag -Entity $folderObject | Out-Null
            Add-Result "Tag on $LabFolder" 'Created'
        } else {
            Add-Result "Tag on $LabFolder" 'Would create'
        }
    } else {
        Add-Result "Tag on $LabFolder" 'Would create'
    }

    # -- 4. Permissions --------------------------------------------------------
    if (-not $ResourcePortGroup) { $ResourcePortGroup = Find-NetworkByVlan -DatacenterView $dcView -VlanId $ResourceVlanId }
    if (-not $ServersPortGroup)  { $ServersPortGroup  = Find-NetworkByVlan -DatacenterView $dcView -VlanId $ServersVlanId }

    $computeViews = @(Get-View -ViewType ComputeResource -SearchRoot $dcView.MoRef -Property Name)
    if ($ComputeResource) { $computeViews = @($computeViews | Where-Object Name -eq $ComputeResource) }
    if ($computeViews.Count -ne 1) {
        throw "Found $($computeViews.Count) clusters or hosts. Name the one for the lab with -ComputeResource ($((Get-View -ViewType ComputeResource -SearchRoot $dcView.MoRef -Property Name).Name -join ', '))."
    }

    if ($roles.Count -eq $roleDefinitions.Count -and $labFolderView) {
        Grant-LabPermission "datacenter $Datacenter"         $dcView        $readOnly                      $false
        Grant-LabPermission "folder $LabFolder"              $labFolderView $roles['TestLab Automation']   $true
        Grant-LabPermission "datastore $Datastore"           $datastoreView $roles['TestLab Automation']   $false
        Grant-LabPermission "port group $ResourcePortGroup"  (Get-EntityView -ViewType Network -Name $ResourcePortGroup -DatacenterView $dcView) $roles['TestLab Automation'] $false
        Grant-LabPermission "port group $ServersPortGroup"   (Get-EntityView -ViewType Network -Name $ServersPortGroup -DatacenterView $dcView)  $roles['TestLab Automation'] $false
        Grant-LabPermission "compute $($computeViews[0].Name)" $computeViews[0] $roles['TestLab Resource']   $true
    } else {
        Add-Result 'Permissions' 'Would set' 'after the roles and folder exist'
    }

    # Global permissions have no PowerCLI cmdlet; the SsoAdmin module sets
    # them through vCenter's inventory service.
    $tagRole = $roles['TestLab Tags']
    if (-not $tagRole) {
        Add-Result 'Global permission' 'Would set' 'TestLab Tags'
    } else {
        $mob = Connect-VcenterServerMOB -Server $Server -Credential $credential @certSkip
        try {
            $granted = @(Get-VcenterServerGlobalPermissions -Server $mob -TargetUser $userUpn)
            if ($granted -contains 'InventoryService.Tagging.AttachTag') {
                Add-Result 'Global permission' 'OK' 'TestLab Tags'
            } elseif ($PSCmdlet.ShouldProcess('Global permissions', "Grant $userUpn TestLab Tags")) {
                Set-VcenterServerGlobalPermission -Server $mob -TargetUser $userUpn -RoleId $tagRole.RoleId -Propagate
                Add-Result 'Global permission' 'Created' 'TestLab Tags'
            } else {
                Add-Result 'Global permission' 'Would set' 'TestLab Tags'
            }
        } catch {
            Add-Result 'Global permission' 'FAILED' "Add it by hand: Administration > Global Permissions > Add, $userUpn, role TestLab Tags, propagate. ($($_.Exception.Message))"
        } finally {
            Disconnect-VcenterServerMOB -Server $mob
        }
    }
} finally {
    Disconnect-SsoAdminServer -Server $sso
    Disconnect-VIServer -Server $vi -Confirm:$false -WhatIf:$false
}

# -- Summary -------------------------------------------------------------------
$results | Format-Table -AutoSize -Wrap | Out-String -Width 160 | Write-Host
$failed = @($results | Where-Object Status -eq 'FAILED')
if ($failed) {
    Write-Warning "$($failed.Count) step(s) need attention; see Detail above."
} else {
    Write-Host "Done. Ansible account: $userUpn  Port groups: $ResourcePortGroup, $ServersPortGroup" -ForegroundColor Green
}
