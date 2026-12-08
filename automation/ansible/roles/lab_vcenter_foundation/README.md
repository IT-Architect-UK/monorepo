# lab_vcenter_foundation role

Creates the vCenter objects that every other test lab step relies on, and
that `testlab-destroy.yml` uses to know what it is allowed to delete.

## What it does

1. **VM folders.** Creates `<lab_vcenter_folder>` (default `TestLab`) and its
   subfolders (`Templates`, `Build`, `Resources`, `Servers`).
2. **Tag.** Makes sure the lab folder carries the `testlab` tag. The tag
   category and tag themselves are created once by
   `infrastructure/testlab/scripts/Initialize-TestLabVCenter.ps1`, so the lab's
   account never needs rights to create or delete tags.
3. **Build media folder.** Creates `testlab/build-media` on the lab datastore,
   for the answer-file ISOs that template builds generate.

Every step is idempotent: running it again changes nothing.

## Variables

All variables come from `inventory/testlab/group_vars/all/lab.yml`:

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_vcenter_datacenter` | `Datacenter` | Datacenter that holds the lab |
| `lab_vcenter_folder` | `TestLab` | Top-level VM folder for everything in the lab |
| `lab_vcenter_subfolders` | `Templates`, `Build`, `Resources`, `Servers` | Folders under it |
| `lab_vcenter_tag_category` / `lab_vcenter_tag` | `lab-managed` / `testlab` | The tag that marks lab objects |
| `lab_vcenter_datastore` | `datastore1` | Datastore for lab VMs and build media |
| `lab_build_media_folder` | `testlab/build-media` | Datastore folder for generated answer-file ISOs |

The calling playbook runs the `lab_preflight` role first, which checks
`local.yml` and the secrets before anything touches vCenter.

## Requirements

Python on the control node: `pyvmomi` and `vcf-sdk` (for tags). See
`infrastructure/testlab/control-node-requirements.txt`.
Collections: `vmware.vmware`, `community.vmware` (`automation/ansible/requirements.yml`).

The vCenter connection (`hostname`, `username`, `password`, `validate_certs`)
is supplied by the calling playbook through `module_defaults`, so the role
never repeats it.
