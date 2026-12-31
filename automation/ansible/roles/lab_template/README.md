# lab_template

Makes the lab's Windows Server 2025 golden template: decides whether a new one
is needed, runs Sysprep on a freshly installed server, tests a clone of the
result and releases it. What is in the template and why is in
[docs/templates.md](../../../../infrastructure/testlab/docs/templates.md).

The installs themselves are done by `lab_windows_iso_install`. The playbook
`testlab-templates.yml` puts the parts in order:

| Tasks | Runs on | What it does |
|-------|---------|--------------|
| `plan` | control node | Compares fingerprints and sets `lab_template_action`: `none`, `test` or `build` |
| `clear` | control node | Deletes what a failed run left behind |
| `tools` | control node | Puts the wanted VMware Tools ISO on the datastore |
| `generalize` | build server | Keeps the record of stock Windows and restarts it into `Invoke-Sysprep.ps1` |
| `seal` | control node | Waits for Sysprep's report, shuts the server down and turns it into a candidate template |
| `test`, `test_domain` | test server | Runs the tests and collects `lab_template_checks` |
| `forget` | domain controller | Removes the test server's computer account and DNS record |
| `release` | control node | Deletes the test server; releases the candidate if every test passed |

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_template_expected_differences` | VMware Tools' services, the lab's WinRM rule, the start type of BITS | What a server made from the template may have that stock Windows does not |
| `lab_template_sysprep_timeout` | `1800` | Seconds Sysprep gets |

Everything else (`lab_template_*`, `lab_vmware_tools_*`) is in `lab.yml`.

`filter_plugins/lab_windows_state.py` compares the two records of
`Get-WindowsState.ps1`; `pytest automation/ansible/roles/lab_template` tests it.
