# lab_pki

The lab's own certificate authority: an AD CS **enterprise root CA**, the
certificates the lab servers need from it, and trust in it on Linux.

Each task file is one entry point, used with `include_role` and `tasks_from`:

| Tasks | Run on | Does |
|-------|--------|------|
| `ca` (also `main`) | The CA server | Installs AD CS and IIS, creates the CA, publishes its certificate and revocation list over HTTP (`http://<ca>/CertEnroll/`), creates and publishes the lab's certificate templates (`lab_pki_templates`) with who may enrol and autoenrol, and the web servers' enrolment group, returns `lab_pki_root_pem`, `lab_pki_root_thumbprint` and `lab_pki_ca_config` |
| `ldap_publish` | The CA server, late in a run | Adds the default LDAP addresses back and publishes the CA certificate and revocation list in AD, retrying while AD replication catches up; returns `lab_pki_ldap_result` |
| `autoenrol_gpo` | A domain controller | The `lab_pki_autoenrol_gpo_name` GPO at the top of the domain: autoenrolment (enrol, renew, replace superseded) for computers and users |
| `dc_ldaps` | Each domain controller | Waits for the DC's automatic certificate, then checks LDAPS on 636 with a full chain check and reports the template it came from; returns `lab_pki_ldaps_result` |
| `windows_cert` | A domain-joined Windows server | Issues (or renews within `lab_pki_renew_days`) a web server certificate for the server's names; returns `lab_pki_windows_cert_thumbprint` |
| `sign_csr` | The CA server | Signs a PEM request from a server outside the domain (`lab_pki_csr_pem`); returns `lab_pki_signed_pem`. The private key never leaves that server |
| `trust_linux` | A RHEL server or the control node (with `become`) | Adds the CA to the system trust store |

The CA server must be in the inventory group `lab_certificate_authority`.

## Settings

In `inventory/testlab/group_vars/all/lab.yml`:

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_pki_ca_common_name` | `TestLab-Root-CA` | CA name |
| `lab_pki_ca_key_length` | `4096` | RSA key size |
| `lab_pki_ca_validity_years` | `10` | CA certificate lifetime |
| `lab_pki_templates` | 4 templates | The lab's certificate templates, each a version 2 copy of a built-in one made with `microsoft.ad.cs_template` (the built-ins stay untouched): **TestLab Web Server** (names in the request, Server Authentication, 2 years), **TestLab Domain Controller** (replaces the three built-in DC templates; LDAPS uses it), **TestLab Computer** (replaces Computer) and **TestLab User** (replaces User, named by UPN). Each entry sets lifetime, key size, key usages, who may enrol and autoenrol, and what it supersedes; keys are never exportable |
| `lab_pki_web_template` | `TestLabWebServer` | The template `windows_cert` and `sign_csr` issue from |
| `lab_pki_web_enroll_group` / `_path` | `GG-PKI-Web-Servers` | Group allowed to enrol for web server certificates (with Domain and Enterprise Admins); `windows_cert` adds its server to it |
| `lab_pki_autoenrol_gpo_name` | `LAB - PKI Autoenrolment` | GPO that turns on autoenrolment |
| `lab_pki_root_anchor` | `/etc/pki/ca-trust/source/anchors/<lab>-root-ca.crt` | Where Linux keeps the CA certificate |

Role defaults tune renewal (`lab_pki_renew_days`) and how long to wait for DC
certificates (`lab_pki_dc_cert_retries`, `lab_pki_dc_cert_delay`).

## Notes

- Creating the CA, offering templates and enrolling all need the domain
  Administrator's rights in AD, which a WinRM logon cannot pass on (the
  "double hop"), so those tasks run through `runas`.
- Revocation is published weekly with no delta lists. The CA starts with
  HTTP addresses only, so its first steps never race AD replication;
  `ldap_publish` adds the LDAP ones at the end of the run. Certificates issued
  before that carry HTTP addresses only. Re-running the role keeps these
  settings and changes nothing else.
- The CA lives as long as the lab. `testlab-destroy.yml` removes the
  control node's trust in it, because the next lab gets a new CA.
