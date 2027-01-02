# The launcher: the whole lab from one command

Builds the test lab from an empty vCenter, or removes every part of it, from an
ordinary computer. Nothing has to be running first, and nothing is installed on
the computer.

**Windows** (PowerShell 5.1 or 7, no administrator rights):

```powershell
powershell -ExecutionPolicy Bypass -File .\infrastructure\testlab\testlab.ps1 build
```

**Linux and macOS:**

```bash
./infrastructure/testlab/testlab.sh build
```

| Command | What it does |
|---------|--------------|
| `build` | Asks for any setting it does not have, checks what the lab needs, builds AAP01, sets it up and runs `lab.sh all` on it. About 20 minutes for AAP01, then about five and a half hours. If the lab is already there, it carries on with a build that did not finish, or else asks which phase to run |
| `build aap` | Runs only that phase, on a lab that is already there. Any phase of [`lab.sh`](../README.md#create) will do. If the phase needs a bigger AAP01, it is enlarged first |
| `build all` | Goes over every phase of a lab that is already there, without asking: a full check |
| `check` | Only the settings and the checks. Changes nothing in vCenter |
| `watch` | Shows the run going on AAP01, or the last one's summary |
| `vpn` | At home, on Windows: sets up the VPN that reaches the lab from outside ([remote-access.md](../docs/remote-access.md)) |
| `vpn check` | From outside, with the VPN on: is the lab in reach? |
| `destroy` | Removes the whole lab, saves what only AAP01 has, then deletes AAP01 too |

`build` is safe to run again: nothing that is already there is built twice.
Once `lab.sh all` has started, it goes on by itself on AAP01. Close the window, or
shut the computer down, and use `watch` later.

An AAP01 with less memory or fewer processors than `lab.yml` now asks for is shut down,
given the difference and started again, but never while it is running a lab phase.

## What has to exist first

[What you need, and what this does not support](../README.md#what-you-need-and-what-this-does-not-support)
has the whole list, and [phase-0-prerequisites.md](../docs/phase-0-prerequisites.md) how to
set each part up. A first `build` or `check` starts with the short version. `check` then
lists everything it finds missing at once.

## What it asks

As little as it can. It uses the first settings it finds:

1. This computer's own, from an earlier run.
2. AAP01's, if vCenter has one: started if it is off. It is found by the mark `build`
   leaves on it, whatever its name or address. The first time, it gives you one line to
   paste on AAP01, so that this computer may sign in there.
3. The copy that the last `destroy` saved, from the datastore.

So a second computer needs only the vCenter address. If AAP01 is running but does not
answer this computer, it stops and says so. `destroy` never asks about the lab itself.
If only an unmarked VM looks like a control node, by its role in the name or its install
disc, it asks whether that is the one. With no control node and no saved copy, `build`
asks before it starts an empty lab.

For a new lab, it signs in first and then shows what vCenter has as numbered lists:
datacenter, cluster, host, datastores, port groups (with their VLAN), ISO folder and ISO
files. Enter takes the suggested one, and a list of one is not a question. A saved
name that vCenter no longer has brings its list back.

What is left are the settings in
[`local.yml.example`](../../../automation/ansible/inventory/testlab/group_vars/all/local.yml.example)
that no list can answer, with the comment above each as the question. It suggests what
it can see: the network and gateway of VMs on the port group you picked, ten addresses
that no VM has, the ESXi host's DNS servers and this computer's network. An answer that
cannot be right is refused. The first is the company prefix that starts every server name (Enter keeps
`ITA`), and the names it gives are shown straight away:
[server-names.md](../docs/server-names.md). This page uses the short name AAP01.

On every run except `watch` and `vpn`, it asks for the Bitwarden access token. That is the only
secret it asks for: the vCenter password comes from Bitwarden, and so do the secrets'
IDs and the vCenter account, found by name. `BWS_ACCESS_TOKEN` in the environment is
used if it is set.

## Where things are kept

Everything is in `.testlab` in your home folder (`TESTLAB_HOME` changes that):

| Item | What it is |
|------|------------|
| `local.yml` | Your settings. No passwords |
| `id_ed25519` | This computer's own key for signing in to AAP01. Keep it private |
| `saved/` | What `destroy` saved from each AAP01 |
| `vcenter-ca.pem`, `known_hosts` | The vCenter authority you agreed to trust, and AAP01's host key |
| `tools/` | [uv](https://docs.astral.sh/uv/), which brings Python and the packages |

The Bitwarden token is never saved here. It goes to AAP01 over SSH, into a file
only its admin user can read. It is never on the install disc or in a log.

## What destroy does, in order

1. Finds AAP01 in vCenter by the mark `build` left on it, or with settings of your own by
   its name or address too. If there is none, it says what is saved from the last one. Signs in to it and proves it is that
   VM, by comparing hardware IDs. Any doubt, and it stops.
2. Names anything in AAP01's home folder that will **not** be saved.
3. Asks you to type AAP01's full name, as vCenter has it.
4. Runs `lab.sh destroy all`, which saves the team repositories from GitLab first.
5. Copies the saved team repositories, firewall backups, logs and settings to
   `saved/` and to `[datastore] testlab/control-node/saved/`, and checks both copies.
   They include OPNsense's `config.xml`, which holds password hashes, so treat both
   places as private.
6. Gives the Red Hat registration back and deletes AAP01 and its install disc.

The saved settings list every SSH key that AAP01 accepted, so the next one accepts them
too. To add a key later, put it in `lab_control_node_ssh_public_keys` in this
computer's `local.yml` and run `build` again.

If a step before the last fails, AAP01 is kept. The next `build` puts the newest
saved copy back before it builds GitLab, from either place, so it also works from
another computer.

An AAP01 whose set-up never finished holds nothing, so it is deleted without steps
4 and 5. Only a VM this tool created itself can count as unfinished.

## How it is put together

| File | What it does |
|------|--------------|
| `../testlab.ps1`, `../testlab.sh` | Fetch uv, check it against `uv.txt` and start `testlab.py`. No lab logic, so the two cannot drift apart |
| `testlab.py` | The commands, step by step |
| `settings.py` | `local.yml`: reading, asking, saving |
| `bitwarden.py` | The access token, passwords and secret IDs |
| `vcenter.py` | Looks in vCenter, and creates, enlarges and deletes AAP01 |
| `choices.py` | What each setting can be: the lists from vCenter, and the suggestions |
| `firewall.py` | Asks OPNsense, read-only, whether the lab can use it |
| `disc.py` | The install disc, from [`../aap01`](../aap01/README.md) |
| `node.py` | AAP01 over SSH: commands, saving and restoring |
| `testlab.py.lock` | The exact version and checksum of every package. After changing the list at the top of `testlab.py`: `uv lock --script testlab.py` |

Tests need no vCenter: `uvx --with-requirements testlab.py pytest`.
