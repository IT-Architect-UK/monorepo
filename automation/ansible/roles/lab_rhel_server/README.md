# lab_rhel_server

The parts every lab RHEL 9 server shares, as separate entry points. Run the
ones a server needs with `include_role` and `tasks_from`:

| Entry point | What it does | Settings |
|-------------|--------------|----------|
| `os` (also `main`) | Red Hat registration (lab activation key), updates, restart if needed, packages, time from the DCs | `lab_rhel_server_packages`, `_hold`, `_ntp_servers` |
| `data_disk` | The second disk as LVM + XFS, mounted. Found by SCSI address; a disk that is not blank is never touched | `lab_rhel_server_data_device`, `_data_vg`, `_data_lv`, `_data_mount` |
| `tls_request` | A key and certificate request, when the current certificate is missing, about to expire, or not from the lab CA. The key never leaves the server | `lab_rhel_server_tls_names`, `_tls_dir`, `_tls_file`, `_tls_renew_days` |
| `tls_install` | The signed certificate, checked against the key | the same |
| `firewall` | Opens the listed ports to the listed networks and closes the rest | `lab_rhel_server_firewall` |

`tls_request` leaves the request in `lab_rhel_server_csr_pem` (empty when there
is nothing to sign). Sign it on the CA server between the two TLS steps:

```yaml
- hosts: lab_certificate_authority
  tasks:
    - ansible.builtin.include_role: { name: lab_pki, tasks_from: sign_csr }
      vars:
        lab_pki_csr_pem: "{{ hostvars[groups['lab_gitlab_host'][0]].lab_rhel_server_csr_pem }}"
```

Always list port 22 for the control node in `lab_rhel_server_firewall`: the
open SSH rule the install starts with is removed.

`playbooks/testlab/testlab-gitlab.yml` uses all of them. FILE01 predates this
role and has its own copies in `lab_binary_repo`.
