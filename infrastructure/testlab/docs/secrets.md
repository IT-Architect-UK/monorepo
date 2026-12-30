# Secrets: Bitwarden Secrets Manager

Every lab password is read from **Bitwarden Secrets Manager** at the moment a
playbook needs it. None of them is written to disk, committed to git or typed
into a playbook.

There are three exceptions. Two are Ansible Automation Platform ([aap.md](aap.md)) and Zabbix
([monitoring.md](monitoring.md)). The passwords inside them are made up by the lab, not
chosen by you, and kept on AAP01 in folders only the admin account can read. The third
is the local Administrator of a server made from the golden template
([templates.md](templates.md)): each gets a random password of its own, kept the same way
in `~/.config/testlab/servers` and deleted with the server.

```
Bitwarden Secrets Manager
  organisation  "Test Lab"          separate from your personal vault
    project     "testlab"           holds only lab secrets
      machine account "ansible-testlab"   Can read, this project only
            │
            │  access token (BWS_ACCESS_TOKEN)
            ▼
  Ansible control node  ──  bitwarden.secrets lookup  ──  vault_lab_* variables
```

The design keeps the blast radius small:

- **A separate organisation.** Secrets Manager lives in its own free
  organisation, so nothing here can see your personal vault, and nothing in
  your personal vault is reachable with the lab token.
- **One project.** Only lab secrets go in the `testlab` project.
- **A read-only machine account, scoped to that one project.** Its token can
  read lab secrets and nothing else: it cannot change them, see other projects
  or reach any vault.
- **An expiring token, held only where it is used.** It can be revoked at any
  time without touching anything else.

The free Secrets Manager plan allows 2 users, 3 projects and 3 machine
accounts, with unlimited secrets, which is plenty for this lab.

## 1. Create the organisation and project

1. In the Bitwarden web app, create a **new organisation** (for example
   `Test Lab`) on the **Free** plan.
2. In its Admin Console, go to **Billing › Subscription**, tick **Subscribe to
   Secrets Manager**, and submit.
3. Open **Secrets Manager** from the product switcher (refresh the page if it
   is not there yet).
4. **Add › Project**, named `testlab`.

## 2. Add the secrets

**Add › Secret** for each of these, in the `testlab` project. Use long random
values from the Bitwarden generator.

| Secret name | What it is | Used from |
|-------------|------------|-----------|
| `vc-testlab-svc@<sso-domain>` | vCenter account `vc-testlab-svc@<sso-domain>` | Step 1 |
| `testlab-admin-password` | Built-in Administrator during builds; on the first DC it becomes the domain Administrator (12+ characters) | Identity step |
| `testlab-dsrm-password` | Directory Services Restore Mode password of the domain controllers | Identity step |
| `testlab-named-admin-password` | Your personal admin account in the lab domain (optional) | Identity step |
| `svc-testlab-seed` | Read-only seed store account `svc-testlab-seed`: its password, or its private key when `lab_seed_auth` is `ssh_key` | Repositories step |
| `svc-ansible` | Read-only download account `svc-ansible`, also used by FILE01 to look users up in AD | Repositories step |
| `repo-admin` | Local administrator `repo-admin` of the binary repository's web admin pages | Repositories step |
| `gitlab-admin` | Local administrator `gitlab-admin` of GitLab | GitLab step |
| `svc-gitlab` | Lab domain account `svc-gitlab`, which GitLab looks people up with | GitLab step |
| `redhat-offline-token` | API token of your Red Hat account, which the lab uses to look after its subscriptions and to download Ansible Automation Platform ([aap.md](aap.md)) | AAP step |
| `opnsense-api-key` | API key of the firewall API user `svc-testlab-fw` ([network.md](network.md)) | Network step |
| `opnsense-api-secret` | The secret half of that API key | Network step |

Name each secret so it is clear what it unlocks; the vCenter one simply
carries the account's own name.

With these exact names, the [launcher](../launcher/README.md) finds each secret by
itself. Otherwise, each secret has an **ID** (a UUID) shown when you open it. Copy
each into `local.yml`:

```yaml
lab_bws_vcenter_password_id: 1b2c3d4e-...
lab_bws_template_admin_password_id: ...
lab_bws_seed_password_id: ...
lab_bws_binary_repo_password_id: ...
lab_bws_binary_repo_admin_password_id: ...
lab_bws_gitlab_admin_password_id: ...
lab_bws_gitlab_ldap_password_id: ...
lab_bws_redhat_token_id: ...
lab_bws_opnsense_api_key_id: ...
lab_bws_opnsense_api_secret_id: ...
```

If your Bitwarden account is in the EU region (`vault.bitwarden.eu`), also set
`lab_bws_base_url: https://vault.bitwarden.eu` in `local.yml`.

## 3. Create the read-only machine account

1. **Add › Machine account**, named `ansible-testlab`.
2. Open it, go to the **Projects** tab, add `testlab` with **Can read**. Do not
   add any other project, and do not choose "Can read, write".
3. Go to **Access tokens › Create access token**. Name it after the machine it
   will live on (for example `control-node-wsl`) and choose an **expiry date**
   rather than "Never". Copy the token straight away: Bitwarden shows it once.

One token per machine makes revoking one machine easy without affecting the
others.

## 4. Put the token on the control node

The token goes in the `BWS_ACCESS_TOKEN` environment variable, read from a
file that only your account can open:

```bash
mkdir -p ~/.config/testlab && chmod 700 ~/.config/testlab
( umask 077 && read -rsp 'Bitwarden access token: ' t && echo "$t" > ~/.config/testlab/bws-token ); echo

# Each session (or add this line to ~/.bashrc):
export BWS_ACCESS_TOKEN="$(cat ~/.config/testlab/bws-token)"
```

`read -s` keeps the token out of your shell history and off the screen. Never
put the token in `local.yml`, in a playbook or in git.

The lookup caches its sign-in state in `~/.config/bitwarden-sm-ansible`.
That folder is private to your account; delete it whenever you revoke a token.

Ansible Automation Platform runs on the same server under another account, which
cannot read this file.

## 5. Check it works

```bash
cd automation/ansible
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-foundation.yml --check
```

The first role, `lab_preflight`, stops with a clear message if the token or
the secret IDs are missing, and confirms the vCenter password can be read
(without printing it).

## Rotate and revoke

| Task | How |
|------|-----|
| **Rotate the token** | Create a new token on the machine account, replace `~/.config/testlab/bws-token`, check a playbook runs, then revoke the old token. |
| **Revoke a token** (lost laptop, leaked token) | Machine account › **Access tokens**, select it, **Revoke**. It stops working at once. |
| **Rotate a password** | Change it on the system first (vCenter, NAS...), then edit the secret's value. The ID stays the same, so `local.yml` does not change. |
| **Shut everything off** | Delete the machine account. Every token it had stops working. |

## Who can see what

| Who | Access |
|-----|--------|
| You | Owner of the `Test Lab` organisation: read and edit all lab secrets |
| `ansible-testlab` machine account | Read only, `testlab` project only |
| Claude, or anyone writing code for the lab | **None.** The code only holds secret IDs, never values, and needs no Bitwarden account |

## The alternative: Ansible Vault

If you would rather not use Bitwarden, copy
`inventory/testlab/group_vars/all/vault.yml.example` to `vault.yml`, fill it
in, run `ansible-vault encrypt vault.yml`, and add `--ask-vault-pass` to every
playbook command. When `vault.yml` exists it loads last, its values win, and
Bitwarden is never called.
