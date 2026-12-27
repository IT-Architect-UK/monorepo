# Server names

No server name is typed anywhere in the lab. Each is worked out from a standard:

| Part | Setting | Values | ITAMWNDC01 | ITALXNAAP01 |
|------|---------|--------|------------|-------------|
| Company prefix | `lab_naming_prefix` | Yours, up to 4 characters | `ITA` | `ITA` |
| Server type | `lab_naming_type_*` | `MW` Windows, `LX` Linux, `VA` appliance | `MW` | `LX` |
| Environment | `lab_naming_environment_*` | `P` production, `N` non-production | `N` | `N` |
| Role | `lab_naming_role_*` | `DC`, `AAP`, `GITLAB`, `RUNNER`, `WSUS`, `FILE`, `CA`, `ZABBIX`, `VC` | `DC` | `AAP` |
| Number | `lab_naming_number_digits` | From the server list, with 2 digits | `01` | `01` |

To see every name without changing anything:

```bash
~/monorepo/infrastructure/testlab/lab.sh names
```

## Use your own standard

The first run asks for the company prefix and saves it in `local.yml`. Every other part
is a setting in `lab.yml` under **Server names**. Copy the line to `local.yml` and change
it there:

```yaml
lab_naming_prefix: ACME
lab_naming_environment: production       # ACMEMWPDC01
lab_naming_role_domain_controller: ADC   # ACMEMWPADC01
lab_naming_pattern: "{prefix}{role}{number}"
```

What each server is comes from
[`resource-servers.csv`](../data/resource-servers.csv): its `role`, `number` and `os`.
Its `address` is the server's place in the ten addresses from
`lab_resource_range_start`: 1 is the first. An exact address in that range works too.
Two columns are normally empty:

| Column | Use it for |
|--------|------------|
| `environment` | A server that differs from the rest of the lab, for example `production` |
| `name` | An exact name that follows no standard. It wins over everything above |

A new role or environment needs only its own code, for example
`lab_naming_role_print_server: PRT` for the role `print_server`.

## Rules that are checked first

Every run checks all the names before it touches anything, and lists every fault at once:

- 15 characters at most, the limit for a Windows computer name. The longest role code,
  `GITLAB`, leaves 4 for the prefix.
- Only letters, digits and hyphens, not all digits, and no hyphen at either end.
- No name or address twice, no address outside the range or the same as the gateway, and a code for every role, type and environment.

## Changing the standard later

Names apply when a server is built. A Windows domain controller, certificate authority or
GitLab server is not safely renamed in place, so a lab gets new names by being rebuilt:
`lab.sh destroy all`, then `lab.sh all`. `destroy all` finds the servers by folder and tag,
so it works whatever they are called. The team scripts are saved first and put back.

If servers with other names are still there, every phase stops and says so. It never
builds a second lab beside the first.

AAP01, the control node, is not part of `lab.sh destroy all`. It gets its new name when the
[launcher](../launcher/README.md) removes and rebuilds it. Until then it works under its
old name, and the lab's DNS lists its address under the new one.

## Addresses that never change

Two DNS aliases stand in for server names in links, certificates and settings:

| Address | Server | Setting |
|---------|--------|---------|
| `gitlab.testlab.private` | GitLab | `lab_gitlab_alias` |
| `repo.testlab.private` | Binary repository | `lab_binary_repo_alias` |
