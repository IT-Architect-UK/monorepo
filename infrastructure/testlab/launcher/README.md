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
| `build` | Asks for any setting it does not have, checks what the lab needs, builds AAP01, sets it up and runs `lab.sh all` on it. About 20 minutes for AAP01, then about three hours |
| `check` | Only the settings and the checks. Changes nothing in vCenter |
| `watch` | Shows the run going on AAP01, or the last one's summary |
| `destroy` | Removes the whole lab, saves what only AAP01 has, then deletes AAP01 too |

`build` is safe to run again: it carries on from wherever the last run got to.
Once `lab.sh all` has started, it goes on by itself on AAP01. Close the window, or
shut the computer down, and use `watch` later.

## What has to exist first

vCenter with a port group for each VLAN, its service account, the Windows Server
2025 and RHEL 9 ISOs, a Red Hat activation key, the Bitwarden secrets, the OPNsense
firewall and the seed store: [phase-0-prerequisites.md](../docs/phase-0-prerequisites.md).
`check` looks for all of them and lists everything that is missing at once. The
computer itself needs to reach the internet, vCenter (443) and AAP01 (22).

## What it asks

On the first run, each setting in
[`local.yml.example`](../../../automation/ansible/inventory/testlab/group_vars/all/local.yml.example),
with the comment above it as the question. The first is the company prefix that starts
every server name (Enter keeps `ITA`), and the names it gives are shown straight away:
[server-names.md](../docs/server-names.md). This page uses the short name AAP01. If AAP01 is already running, it takes
AAP01's own settings instead, after asking you to allow this computer's SSH key
there once.

On every run except `watch`, the Bitwarden access token. That is the only secret
it asks for: the vCenter password comes from Bitwarden, and so do the secrets'
IDs, found by name. `BWS_ACCESS_TOKEN` in the environment is used if it is set.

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

1. Finds AAP01 in vCenter by the mark `build` left on it, its name or its address, so
   one built under an earlier name is found too. Signs in to it and proves it is that
   VM, by comparing hardware IDs. Any doubt, and it stops.
2. Names anything in AAP01's home folder that will **not** be saved.
3. Asks you to type AAP01's full name, as vCenter has it.
4. Runs `lab.sh destroy all`, which saves the team repositories from GitLab first.
5. Copies the saved team repositories, firewall backups, logs and settings to
   `saved/` and to `[datastore] testlab/control-node/saved/`, and checks both copies.
   They include OPNsense's `config.xml`, which holds password hashes, so treat both
   places as private.
6. Gives the Red Hat registration back and deletes AAP01 and its install disc.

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
| `vcenter.py` | Looks in vCenter, and creates and deletes AAP01 |
| `disc.py` | The install disc, from [`../aap01`](../aap01/README.md) |
| `node.py` | AAP01 over SSH: commands, saving and restoring |
| `testlab.py.lock` | The exact version and checksum of every package. After changing the list at the top of `testlab.py`: `uv lock --script testlab.py` |

Tests need no vCenter: `uvx --with-requirements testlab.py pytest`.
