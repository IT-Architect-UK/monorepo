# lab_ad role

Builds and checks the lab's Active Directory forest. It runs in stages, each
called with `tasks_from` by `playbooks/testlab/testlab-identity.yml`, because
the stages run on different domain controllers in a fixed order.

| Stage | Runs on | What it does |
|-------|---------|--------------|
| `forest` | First DC | Creates the forest with DNS (`microsoft.ad.domain`), reboots, waits for AD |
| `site` | First DC | Renames the default site, adds the lab subnets, turns on the Recycle Bin, sets DNS forwarders, reverse zones and records, and the PDC emulator's time source |
| `replica` | Other DCs | Points DNS at the first DC and promotes into the lab site with DNS |
| `dns_client` | Every DC | DNS servers in the recommended order: partner DCs, itself, loopback |
| `objects` | First DC | OUs, groups and service accounts from the CSV files in `infrastructure/testlab/data/`, GPO inheritance blocks, and `redircmp` |
| `verify` | Every DC | dcdiag, replication, partners, LDAP over UDP, SYSVOL and DNS checks, retried while a new DC settles; results go to the run summary |

Every stage is idempotent.

## Filters

`filter_plugins/lab_ad.py` (unit tests in `tests/`):

- `lab_ad_reverse_zone`: `192.168.8.0/24` → `8.168.192.in-addr.arpa`
- `lab_ad_domain_dn`: `testlab.private` → `DC=testlab,DC=private`

The tests also check the AD CSV files: parents before children, and every
group and account in an OU the CSV creates.

## Variables

The forest settings (`lab_domain`, `lab_netbios`, `lab_ad_*`) are in
`inventory/testlab/group_vars/all/lab.yml`. The role's own defaults only tune
waiting: `lab_ad_ready_retries`/`_delay` for AD Web Services after a reboot,
`lab_ad_verify_retries`/`_delay` for the health checks, and
`lab_ad_dcdiag_tests`.
