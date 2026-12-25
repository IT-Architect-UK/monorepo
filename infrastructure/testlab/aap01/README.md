# AAP01: the lab's control node

AAP01 (RHEL 9, on the resource VLAN) is built first, before any of the lab exists,
and runs every lab playbook from its command line. Red Hat Ansible Automation
Platform is installed on the same VM later in the build order.

The [launcher](../launcher/README.md) builds it from any computer:
`testlab.ps1 build` or `testlab.sh build`. Nothing here is run by hand.

AAP01 lives **outside** the `TestLab` VM folder and carries no `testlab` tag, so
`lab.sh destroy all`, which runs on it, never removes it. Only the launcher's
`destroy` does.

## Files

| File | What it is |
|------|------------|
| `ks.cfg.template` | Kickstart: unattended RHEL 9 install, static IP, SSH keys only, root locked |
| `bootstrap-aap01.sh` | Registers the subscription, installs Ansible, clones this repo, places `local.yml`, trusts vCenter's certificate authority and runs the vCenter foundation playbook. Safe to run again |

The launcher fills in the kickstart from `lab.yml` and `local.yml`, and writes it
to a small disc labelled `OEMDRV` with the bootstrap script and `local.yml`. The
RHEL installer reads a kickstart from any disc with that label automatically, so
nothing is typed at the boot prompt. Nothing secret is on the disc.

Size, extra SSH keys: the `lab_control_node_*` settings in `lab.yml`. Name and
address: the `aap` row of `../data/resource-servers.csv`. Keyboard, language and
time zone: the `lab_rhel_*` settings, shared with the lab's other RHEL servers.
