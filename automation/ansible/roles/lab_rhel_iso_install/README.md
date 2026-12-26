# lab_rhel_iso_install

Installs one RHEL 9 server from the RHEL DVD with no keyboard input, the same
way `lab_windows_iso_install` does for Windows. Used by the repositories phase
for FILE01.

## How it works

1. **create.yml** (on the control node)
   - makes sure the control node has its lab SSH key (`lab_rhel_ssh_key`,
     created on first use)
   - renders `ks.cfg` and packs it into a small disc labelled `OEMDRV`, which
     the RHEL installer reads automatically
   - creates the VM in its vCenter folder: UEFI with Secure Boot, paravirtual
     SCSI, VMXNET3, an OS disk and an optional data disk, the RHEL DVD and the
     kickstart disc
   - tags it as lab-owned and powers it on. The DVD's boot menu starts the
     installer after a minute.
2. **finish.yml**
   - waits for the VM to power off, which the kickstart does when it is done
   - removes both DVD drives and deletes the kickstart disc
   - powers it on and waits for SSH

Both stages do nothing on a server that is already built, so re-running a
phase never rebuilds anything. To build several servers at once, call
`tasks_from: create` for each, then `tasks_from: finish` for each.

## What the kickstart sets

- static address, gateway, DNS servers and the lab search domain; IPv6 off
  (`lab_disable_ipv6`)
- the OS disk (disk 0 in vCenter, chosen by its SCSI address because names
  like `sda` can change between boots) with LVM; a data disk (disk 1) is left
  blank for the server's own role to set up
- `labadmin` (`lab_rhel_admin_user`): no password, SSH keys only, passwordless
  sudo; root is locked. Its keys are the control node's lab key plus every key
  in `lab_rhel_extra_authorized_keys_file` (by default, the keys allowed on the
  control node itself)
- SELinux enforcing, firewalld on with SSH only, open-vm-tools

Nothing secret is on the kickstart disc. Subscription registration and
everything else happen afterwards, from Ansible.

## Inputs

| Variable | Meaning |
|----------|---------|
| `lab_rhel_iso_install_server` | `hostname`, `ip_address`, `prefix`, `gateway`, `dns_servers`, `vcenter_folder`, `portgroup`, `description`; optional `cpu`, `memory_mb`, `os_disk_gb`, `data_disk_gb` |
| `lab_iso_rhel_9` | File name of the RHEL 9 DVD in the ISO library |
| `lab_rhel_*` | Defaults in `inventory/testlab/group_vars/all/lab.yml` |

## When it fails

If the install has not finished within `lab_rhel_iso_install_timeout` seconds,
the role saves a console screenshot in `~/testlab-logs` and stops with its
path. Fix the cause, delete the half-built VM in vCenter and run the phase
again.
