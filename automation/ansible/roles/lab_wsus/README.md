# lab_wsus

Windows Server Update Services for the lab: installs and configures WSUS on a
domain-joined server, creates the client GPO and proves it with a real scan.
Every setting comes from `lab_wsus_*` in
`inventory/testlab/group_vars/all/lab.yml`; change one and run the phase again.

| Tasks | Run on | Does |
|-------|--------|------|
| `main` | The WSUS server | WSUS with the Windows Internal Database and content in `lab_wsus_content_dir`; HTTPS on `lab_wsus_https_port` with a lab CA certificate (`lab_pki`); upstream Microsoft Update, languages, products and classifications; computer groups, the lab's automatic approval rule and the daily sync; starts the first full sync; weekly clean-up task; Windows Firewall for the lab networks. Returns `lab_wsus_summary` |
| `gpo` | A domain controller | Creates or updates the GPO `lab_wsus_gpo_name` (WSUS address, client-side targeting to `lab_wsus_default_group`, download and notify) and links it to `lab_wsus_gpo_links` |
| `verify` | A test client (the first DC) | Applies the GPO, runs an update scan against WSUS as SYSTEM, then checks WSUS has registered the client. Returns `lab_wsus_verify_results`; never fails by itself |

The WSUS server must be in the inventory group `lab_wsus`.

## Notes

- A new WSUS knows no products until it has synchronised its categories, so
  the first run waits for a categories-only sync
  (`lab_wsus_category_sync_minutes`) before choosing products. The full sync
  that follows runs in the background and can take hours.
- Once HTTPS is on, the WSUS web services refuse plain HTTP, so every task
  talks to WSUS by its certificate name over SSL (`lab_wsus_server_name`).
  Update files are still served on 8530, as WSUS is designed.
- Only the approval rule named `lab_wsus_auto_approve_rule_name` is managed (WSUS accepts only plain names: letters and spaces).
  Approvals you make by hand are left alone.
- Content cannot be moved by the role: if WSUS already keeps it elsewhere,
  the run stops and says so.
