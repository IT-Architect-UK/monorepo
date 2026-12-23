# lab_binary_repo

Turns a fresh RHEL 9 server into the lab's **binary repository**: files served
over HTTPS by [SFTPGo](https://github.com/drakkan/sftpgo) in a Podman
container, sign-in with lab domain accounts, and content pulled from the seed
store (SFTP, SMB or HTTPS, from `lab_seed_*`) and checked against its manifest.

The private key never leaves the server, so the role has two entry points
with a signing step on the CA server between them:

```yaml
- hosts: lab_binary_repository
  roles: [lab_binary_repo]                # prepare, make a certificate request

- hosts: lab_certificate_authority
  tasks:
    - ansible.builtin.include_role: { name: lab_pki, tasks_from: sign_csr }
      vars:
        lab_pki_csr_pem: "{{ hostvars[groups['lab_binary_repository'][0]].lab_binary_repo_csr_pem }}"

- hosts: lab_binary_repository
  tasks:
    - ansible.builtin.include_role: { name: lab_binary_repo, tasks_from: serve }
```

`playbooks/testlab/testlab-repositories.yml` does exactly this.

## What each stage does

**main** (prepare)
- registers with Red Hat (lab activation key), applies updates, restarts if
  they need it, installs Podman, lftp and rsync, and takes time from the DCs
- the data disk (`lab_binary_repo_data_device`, by default found by its
  SCSI address; a disk that is not blank is never touched) as LVM + XFS on
  `/srv/repo`
- trusts the lab CA (`lab_pki` `trust_linux`)
- makes a key and certificate request when there is no certificate or it
  expires within `lab_binary_repo_renew_days`; otherwise
  `lab_binary_repo_csr_pem` is empty and signing is skipped

**serve**
- installs the signed certificate and checks it matches the key
- SFTPGo as a Podman Quadlet (`sftpgo.service`): WebDAV over HTTPS for
  downloads, the web pages on `lab_binary_repo_web_port`, SFTP off, TLS 1.2+.
  Groups and folders come from `groups.json`, loaded at every start
- firewalld: 443 forwarded to WebDAV for the lab and admin networks; SSH and
  the web pages for the admin networks and the control node only
- `testlab-seed-sync` (script, service, hourly timer): copy the seed store
  into staging by `lab_seed_protocol` (SFTP with a password or SSH key, SMB,
  or HTTPS file by file from the manifest), check it against `checksums.sha256`, then copy it
  over the served folder. A failed check keeps the last good copy. Runs once
  straight away; the result is in `lab_binary_repo_seed_result`

**scripts_ready**, **scripts_install**, **scripts_start** (run by the gitlab phase)
- `testlab-script-sync` (script, service, 15-minute timer): copy `main` of
  every team repository in GitLab to `/srv/repo/scripts/<team>/<environment>`,
  served as `/scripts`. The read-only tokens are made on the control node
  between `scripts_install`, which says which teams need one
  (`lab_binary_repo_script_tokens_needed`), and `scripts_start`
- `scripts_now` runs one sync, `scripts_verify` checks that the seed sync and
  the tokens leave the scripts and GitLab alone, `scripts_stop` turns the sync
  off when GitLab is destroyed

**seed_check** (on the control node, before anything is built)
- signs in to the seed store with the same protocol, account and credential
  and lists the folder (HTTPS: fetches the manifest). Leaves `{ ok, detail }`
  in `lab_binary_repo_seed_check`, with a plain reason on failure

## Access

| AD group | SFTPGo group | Gets |
|----------|--------------|------|
| `GG-Repo-Readers` | `gg-repo-readers` | Download everything |
| `GG-Repo-Admins` | `gg-repo-admins` | Download everything, plus `/evidence` |

Sign-in goes through the SFTPGo LDAP plugin over LDAPS to the DCs, binding as
`lab_binary_repo_username` (svc-ansible). Users in neither group are refused.
Content is read only for everyone; it changes only through the two syncs.
`lab_binary_repo_admin_username` is a local break-glass admin for the admin
pages.

## Settings

The lab-wide settings are `lab_binary_repo_*` and `lab_seed_*` in
`inventory/testlab/group_vars/all/lab.yml` (address, image, groups, folders,
data disk, sync interval, NAS). The role's defaults hold only server-local
paths and ports.

## Troubleshooting on FILE01

| What | Command |
|------|---------|
| SFTPGo | `systemctl status sftpgo`, `journalctl -u sftpgo` |
| Last seed pull | `cat /srv/repo/seed-sync-status.json`, `journalctl -u testlab-seed-sync` |
| Pull now | `sudo systemctl start testlab-seed-sync` |
| Last script copy | `cat /srv/repo/script-sync-status.json`, `journalctl -u testlab-script-sync` |
| Copy scripts now | `sudo systemctl start testlab-script-sync` |
| SFTP host key changed (NAS replaced) | `sudo rm /etc/testlab/seed-known-hosts`, then run the phase again |
