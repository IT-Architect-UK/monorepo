# lab_vpn

A WireGuard VPN on an OPNsense firewall, so that a laptop reaches the lab from
anywhere. What it is for, and how to use it, is in
[infrastructure/testlab/docs/remote-access.md](../../../../infrastructure/testlab/docs/remote-access.md).

## What a run does

1. Checks the OPNsense version, the API user's rights, and that the VPN's
   addresses and port are free.
2. Saves the firewall's `config.xml` on the control node.
3. Adds or changes only these objects, and leaves one that is right alone:

   | Object | Name |
   |--------|------|
   | WireGuard instance | `home-vpn` |
   | WireGuard peer, one per device | The device's own name |
   | Alias | `HOME_VPN_NETWORKS` |
   | Firewall rules | `HOME_VPN: ...` (three) |

4. Waits until the firewall says the tunnel is up.

If a change fails, or the tunnel does not start, the run undoes its own changes
one by one, newest first. It does not use the firewall's configuration history
for that, because OPNsense can be set to keep only a few entries of it.

The names do not start with `LAB_`, so the `lab_firewall` role, and destroying
the lab, leave the VPN alone.

## Variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_vpn_state` | `present` | `absent` removes all of the above |
| `lab_vpn_device`, `lab_vpn_public_key` | empty | A device to add, or to give a new key |
| `lab_vpn_remove` | empty | A device to shut out |
| `lab_vpn_api_timeout` | `30` | Seconds to wait for each API call |

`lab_vpn_network`, `lab_vpn_port` and the other settings of the VPN are in the
lab inventory, next to `lab_opnsense_*`.

The logic is Python, in `module_utils/lab_vpn_core.py`, with tests against a
stand-in firewall: `python3 -m pytest automation/ansible/roles/lab_vpn/tests`.
