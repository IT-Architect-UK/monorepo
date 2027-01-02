# Network: lab rule groups on the firewall

The lab sits on two VLANs behind an existing OPNsense router. The `network`
phase manages the lab's own firewall rules on it through the OPNsense API, the
way rule groups are run on an enterprise firewall:

- **Service groups** bundle the ports one service needs, for example
  `LAB_SVC_AD_TCP` and `LAB_SVC_AD_UDP` for Active Directory.
- **Server groups** are aliases that list lab servers by OS
  (`LAB_GRP_OS_WINDOWS`, `LAB_GRP_OS_LINUX`) and by role
  (`LAB_GRP_ROLE_DOMAIN_CONTROLLER`, ...). Membership comes from the server
  CSVs, so a server joins its groups when it is added to a CSV.
- **Rule groups** are collections of rules between those groups, each shown
  as an OPNsense category: `LAB_BASELINE_WINDOWS` and `LAB_BASELINE_LINUX`
  are the standard rule sets every server of that OS gets, and role rules sit
  on top.

OPNsense allows 31 characters in an alias name. A longer one is cut and ends in
four characters worked out from the full name, such as
`LAB_GRP_ROLE_CERTIFICATE_A_19F4` for the certificate authority; its description
has the full wording. Everything OPNsense would refuse stops the run before the
first change.

Rules only ever name groups, so adding a server changes an alias, never a
rule. The whole policy is one file:
[data/firewall-policy.yml](../data/firewall-policy.yml).

## How it is kept safe on a live router

The router also serves the rest of the network, so the automation is fenced in:

| Safeguard | How |
|-----------|-----|
| Lab objects only | Every alias, category and rule it creates starts with `LAB_`. It never reads for changes, edits or deletes anything without that prefix. |
| Your rules untouched | Lab rules are floating rules. The VLAN interface rules stay exactly as they are. |
| Least privilege | A dedicated API user holds only the privileges below. |
| Backup first | Every run saves the firewall's `config.xml` to `~/testlab-backups/opnsense/` on the control node before it changes anything. |
| Preview | `--check` reads the firewall and lists what would change, without changing it. |
| Automatic rollback | If any change fails part-way, the run reverts the firewall to its configuration from just before the run (from OPNsense's own configuration history) and reloads it. |
| Manual rollback | If the control node loses the firewall altogether, revert in **System › Configuration › History** on the firewall, or restore the saved `config.xml`. OPNsense 26.x has no API timer that rolls back on its own, so lab rules must never block the control node's path to the firewall. |
| Clean removal | `testlab-destroy.yml` deletes every `LAB_` object and nothing else. |

## Packet size on the VLAN interfaces

If the router port that carries the VLANs has an MTU below 1500, give the lab's
server VLAN interface the same MTU, and an MSS 40 lower (for example 1492 and
1452). Without that, large packets between the VLANs are lost without an error:
ping and sign-in work, but WinRM stops with a read timeout. This is a setting of
the VLAN interface itself, so the lab's automation does not change it.

## Rollout

The lab moves to default block in stages, so nothing breaks at once:

1. **Check and preview**: `--check` confirms the API, takes a backup and lists the changes.
2. **Allow rules only**: groups and allow rules are created. Traffic is not
   affected yet, because the VLANs still have their default allow rules.
3. **Default block for lab servers** (later step): block-and-log rules for the
   lab address ranges, then a few days of watching the firewall log.

## One-time setup: the API user

On the OPNsense web GUI:

1. **System › Access › Users › +**. Username `svc-testlab-fw`, tick
   **Generate a scrambled password**, and save.
2. Edit the user. Under **Effective Privileges**, add:
   - `Firewall: Alias: Edit`
   - `Firewall: Categories`
   - `Firewall: Rules [new]`
   - `Diagnostics: Configuration History` (for the backup)

   For the VPN ([remote-access.md](remote-access.md)), and only then, also
   `VPN: WireGuard: Configuration`.

   Save. If a name differs on your version, the network phase's first check
   names the one that is missing.
3. Still on the user, under **API keys**, press **+**. The browser downloads
   `apikey.txt`, holding `key=` and `secret=`.
4. In Bitwarden Secrets Manager, project `testlab`, add two secrets:
   `opnsense-api-key` (the key) and
   `opnsense-api-secret` (the secret). Then delete `apikey.txt`.
5. Put the two secret IDs in `local.yml`:

   ```yaml
   lab_bws_opnsense_api_key_id: <ID of opnsense-api-key>
   lab_bws_opnsense_api_secret_id: <ID of opnsense-api-secret>
   ```

The control node reaches the API at `lab_opnsense_url` (by default the
resource VLAN gateway, `https://192.168.8.1`). Keep certificate checks on:

- If the web GUI uses a certificate from a public CA (Let's Encrypt, for
  example), set `lab_opnsense_url` to the firewall's DNS name that the
  certificate covers. The control node already trusts public CAs.
- If it uses a certificate from your own CA, add that CA to the control
  node's trust store (as AAP01's bootstrap does for vCenter).

`lab_opnsense_validate_certs: false` exists only as a last resort.

## Run it

```bash
cd automation/ansible

# Preview: checks the API, saves a backup, lists the changes
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-network.yml --check

# Apply
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-network.yml
```

Running it again with no policy or CSV change makes no changes: each object
carries a short fingerprint of its settings at the end of its description, and
only objects whose fingerprint differs are rewritten.

## Settings

| Variable | What it is |
|----------|------------|
| `lab_opnsense_url` | Firewall API base URL |
| `lab_opnsense_validate_certs` | Check the firewall's certificate |
| `lab_opnsense_backup_dir` | Where `config.xml` backups are saved |
| `lab_admin_cidrs` | Networks you manage the lab from. The VPN joins them once there is one |
| `lab_upstream_dns` | DNS outside the lab, used by the DC forwarders |
| `lab_bws_opnsense_api_key_id`, `lab_bws_opnsense_api_secret_id` | Bitwarden IDs of the API key and secret |

Role defaults (`roles/lab_firewall/defaults/main.yml`) set the prefix, the
policy file, the server CSVs and the rule numbering.
