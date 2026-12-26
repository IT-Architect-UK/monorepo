# lab_redhat_cleanup role

Keeps the lab from leaving unused systems in the Red Hat account. The no-cost
subscription covers 16 systems, and every rebuilt server registers as a new one.

| Entry point | Runs on | What it does |
|-------------|---------|--------------|
| `unregister` | A Linux server about to be deleted | Gives its own registration back |
| `main` | The control node, after the VMs are deleted | Removes what is still registered under `lab_redhat_cleanup_names`, and any earlier control node. Sets `lab_redhat_cleanup_result`, one line for the summary |
| `domain` | The control node | Removes everything in the lab's domain except `lab_redhat_cleanup_keep_ids` and `lab_redhat_cleanup_keep_names` |
| `identity` | Any Linux server | Sets `lab_redhat_cleanup_id`, the ID of its registration |

`main` never fails a destroy. Without a Red Hat API token
(`lab_bws_redhat_token_id`) it does nothing and says so.

Several registrations can share one name, so the ones in use are recognised by
their ID. The work is done by the module
`library/lab_redhat_systems.py`; systems outside the lab's
names are never touched.

To clear leftovers from any earlier build, whatever the servers were called then:

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy registrations --check   # list them
~/monorepo/infrastructure/testlab/lab.sh destroy registrations           # remove them
```
