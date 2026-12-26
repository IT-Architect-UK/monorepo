# lab_ipv6

Turns IPv6 off, or back on, on lab servers that already exist, as
`lab_disable_ipv6` in `lab.yml` says. Used by `playbooks/testlab/testlab-ipv6.yml`,
which `lab.sh ipv6` runs.

New servers do not need this role: `firstlogon.ps1` (role `lab_windows_iso_install`)
and the kickstarts (role `lab_rhel_iso_install`, and `aap01/ks.cfg.template`) apply the
same setting while they install.

| Entry point | What it does |
|-------------|--------------|
| `linux` | Sets `ipv6.method` on the network card's NetworkManager connection and applies it at once. IPv4 connections stay up, and `::1` stays |
| `windows` | Sets `DisabledComponents` to `0xFF` (off) or `0` (the Windows default), restarts the server if that was not in effect, and checks the result |
| `domain_controller` | `windows`, then the `lab_ad` health checks. A DC that fails them is put back as it was, and `lab_ipv6_put_back` holds the reason |

Every entry point does nothing on a server that is already right.

| Variable | Meaning |
|----------|---------|
| `lab_ipv6_disable` | `true` for off, `false` for on (default `lab_disable_ipv6`) |
| `lab_ipv6_reboot_timeout` | Seconds a Windows server may take to restart (default 1800) |

Each sets `lab_ipv6_is_off` on the server, for the run summary.
