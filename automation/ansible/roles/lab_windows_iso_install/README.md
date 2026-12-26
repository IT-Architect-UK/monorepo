# lab_windows_iso_install role

Installs a Windows Server 2025 VM straight from the ISO, unattended, and hands
it back reachable over WinRM over HTTPS. The lab uses it for servers that must
exist before the golden templates do (the domain controllers); the template
build will reuse it.

## What it does

`create.yml` (skipped if the VM already exists in its folder):

1. Renders `autounattend.xml` and `firstlogon.ps1` from `templates/` and packs
   them into a small ISO (`<hostname>-answer.iso`), uploaded to the build
   media folder on the datastore.
2. Creates the VM with the layer 1 baseline hardware: UEFI with Secure Boot,
   paravirtual SCSI, VMXNET3, C: and D: disks, and three DVD drives (Windows
   ISO, answer-file ISO, the ESXi host's VMware Tools ISO).
3. Tags it, powers it on and presses Enter through the UEFI "Press any key to
   boot from CD or DVD" prompt.

`finish.yml`:

1. Waits for the server to shut itself down, which `firstlogon.ps1` does only
   when every step worked. On a timeout it saves a console screenshot.
2. Removes the answer-file and Tools DVDs, deletes the answer-file ISO from
   the datastore, powers the server on and waits for WinRM.

`firstlogon.ps1` sets the static address and DNS servers, turns
IPv6 off (`lab_disable_ipv6`), moves the install
DVD to Z:, formats the data disk as D:, installs VMware Tools, and opens WinRM
over HTTPS (self-signed certificate, NTLM, Basic off) to the control node only.

To build several servers in parallel, run `tasks_from: create` for each, then
`tasks_from: finish` for each. `main.yml` does both for one server.

## Variables

| Variable | Meaning |
|----------|---------|
| `lab_windows_iso_install_server` | The server: `hostname`, `ip_address`, `prefix`, `gateway`, `dns_servers`, `vcenter_folder`, `portgroup`, `image_name`, `description`; optional `cpu`, `memory_mb`, `os_disk_gb`, `data_disk_gb` |
| `lab_windows_iso_install_winrm_source` | The only address allowed to reach WinRM (the control node) |
| `lab_windows_iso_install_timeout` | Seconds to wait for Setup and first logon (default `lab_template_build_boot_wait_seconds`) |
| `lab_windows_iso_install_boot_keypresses` | Enter presses after power on (default 30, one a second) |

Everything else (product key, firmware, controller, NIC, Tools ISO, locale,
baseline hardware, Administrator password) comes from the `lab_windows_*`
settings in `inventory/testlab/group_vars/all/lab.yml`.
