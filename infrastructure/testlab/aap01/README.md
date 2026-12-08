# AAP01: the lab's control node

AAP01 (RHEL 9, VLAN 8, `.192`) is built first, by hand-off-free install, and
runs every lab playbook from its command line. Red Hat Ansible Automation
Platform is installed on the same VM later in the build order.

AAP01 lives **outside** the `TestLab` VM folder and carries no `testlab` tag,
so `testlab-destroy.yml` never removes the machine that runs it.

## Files

| File | What it is |
|------|------------|
| `ks.cfg.template` | Kickstart: unattended RHEL 9 install, static IP, SSH key only, root locked |
| `make-kickstart-iso.py` | Renders the kickstart and writes it, with the two files below, to a small disc labelled `OEMDRV` |
| `bootstrap-aap01.sh` | First login: registers the subscription, installs Ansible, clones this repo, places `local.yml` and the Bitwarden token, runs the vCenter foundation playbook |
| `../scripts/New-TestLabAap01.ps1` | From a Windows PC: uploads any ISO not yet on the datastore, creates the VM, powers it on |

The RHEL installer reads a kickstart from any disc labelled `OEMDRV`
automatically, so nothing is typed at the boot prompt.

## Build it

```bash
# 1. The OEMDRV disc (any machine with Python 3 and pycdlib)
python3 make-kickstart-iso.py \
  --ssh-public-key ~/.ssh/id_ed25519.pub \
  --local-yml ../../../automation/ansible/inventory/testlab/group_vars/all/local.yml \
  --output aap01-oemdrv.iso
```

```powershell
# 2. The VM (Windows, PowerShell 7). -AllowClobber: Hyper-V also has Get-VM etc.
Install-Module VCF.PowerCLI -Scope CurrentUser -AllowClobber
.\New-TestLabAap01.ps1 -Server <vcenter> -Datacenter <dc> -Datastore <datastore> `
    -KickstartIso aap01-oemdrv.iso
```

`-RhelIso` defaults to the one `rhel-9*-x86_64-dvd.iso` already in the
datastore's ISO folder; give a local path instead to have it uploaded.

```bash
# 3. About ten minutes later
ssh labadmin@192.168.8.192
~/testlab-seed/bootstrap-aap01.sh
```

The bootstrap registers RHEL with the activation key in `local.yml`
(`lab_rhsm_org_id`, `lab_rhsm_activation_key`; it asks for your Red Hat login
only if those are empty), asks once for the Bitwarden machine-account token,
then finishes on its own. It is
safe to run again.

Network, user name, locale and time zone are options of
`make-kickstart-iso.py`; run it with `--help` to see them.
