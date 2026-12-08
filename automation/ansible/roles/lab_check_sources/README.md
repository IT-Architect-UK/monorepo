# lab_check_sources role

Checks that the installation ISOs the lab needs are in the **ISO library**, a
folder on a vCenter datastore, before any step tries to use them.

ISOs are uploaded once, by hand, and the lab only reads them, so creating or
destroying the lab never copies or deletes an ISO. See
`infrastructure/testlab/docs/source-files.md` for where each ISO comes from
and how to upload it.

## What it does

1. Looks up each ISO in `lab_check_sources_isos` at
   `[lab_iso_datastore] lab_iso_folder/`.
2. Stops with upload instructions if one is missing or empty, and with
   vCenter's own message if vCenter could not be read.

The seed store (GPO backups, branding, installers, scripts) is checked by the
step that builds the binary repository, because that step pulls from it.

## Variables

| Variable | Where | Meaning |
|----------|-------|---------|
| `lab_iso_datastore` | lab.yml / local.yml | Datastore that holds the ISO folder |
| `lab_iso_folder` | lab.yml / local.yml | ISO folder on it (default `ISO`) |
| `lab_iso_windows_server_2025` | lab.yml | File name of the Windows Server 2025 ISO |
| `lab_iso_vmware_tools_windows` | lab.yml | File name of the VMware Tools ISO |
| `lab_check_sources_isos` | role default | The ISOs to check (built from the two above) |

## Requirements

The vCenter connection is supplied by the calling playbook's
`module_defaults`. Collection: `community.vmware`.
