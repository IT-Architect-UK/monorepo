# Remote access: a VPN into the lab

WireGuard on the OPNsense firewall lets a Windows laptop reach the lab from
anywhere, as if it were at home. It is optional, and not part of building the lab.

## Set it up

1. **Once, on OPNsense.** Give the lab's API user (`svc-testlab-fw`, see
   [network.md](network.md)) one more privilege, under **System › Access › Users**:
   `VPN: WireGuard: Configuration`.
2. **On the laptop, at home:**

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\testlab.ps1 vpn
   ```

   It makes the laptop's keys, sets up the firewall through the control node, and
   installs the [WireGuard app](https://www.wireguard.com/install/) with the tunnel
   `home-lab`. Windows asks for administrator approval once.
3. **On another network**, such as your phone's hotspot, switch `home-lab` on in
   the WireGuard app, then:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\testlab.ps1 vpn check
   ```

   It proves that the control node, vCenter and the lab's names are in reach, and
   that the traffic goes through the VPN.

Switch the tunnel on when you are away, and off at home. To give the laptop a new
key, or to add another laptop, run step 2 again there.

## How it is set up

| Part | Setting | Default |
|------|---------|---------|
| The VPN's own network | `lab_vpn_network` | `10.99.8.0/24`. The firewall has `.1`, the first device `.2` |
| Port, on the internet side | `lab_vpn_port` | UDP 51820, the only thing that is opened |
| Public address | `lab_vpn_public_address` | One of the firewall's fixed addresses, without a port forward if there is one |
| What devices may reach | `lab_vpn_reach` | `lab_admin_cidrs` and both lab networks |
| Largest packet | `lab_vpn_mtu` | 1280, which fits any broadband, guest Wi-Fi or phone |

- **Keys.** The private key is made on the laptop and stays there. WireGuard does
  not answer anyone who has no key, so a port scan does not find it.
- **Traffic.** Only the networks above go through the VPN. Names are looked up by
  the firewall while it is on.
- **The same addresses elsewhere.** If the network you visit uses one of yours, such
  as `192.168.2.0/24`, yours wins while the VPN is on.
- **Servers with a firewall of their own.** The run gives the VPN what the first
  network in `lab_admin_cidrs` may use. A server that is built later gets the same.
- **OPNsense 26.7.3 or newer** is required: 26.7.2
  [fixed a flaw](https://docs.opnsense.org/releases/CE_26.7.html) that could let
  forged traffic into a tunnel.

## When something is wrong

**The run fails.** It undoes its own changes on the firewall, one by one, and says so.
The firewall's whole configuration from before the run is in
`~/testlab-backups/opnsense/` on the control node.

**The tunnel is on, but nothing answers.** Some guest Wi-Fi blocks the port. Try your
phone's hotspot.

**A laptop is lost.** Shut it out at once, from a computer at home. Either untick it
on OPNsense under **VPN › WireGuard › Peers** and press **Apply**, or on the control
node, with the laptop's Windows name:

```bash
~/monorepo/infrastructure/testlab/lab.sh vpn -e lab_vpn_remove=LAPTOP
```

## Remove it

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy vpn
```

This takes everything off the firewall and the Linux servers again. On the laptop,
delete the tunnel in the WireGuard app. `destroy all` leaves the VPN alone, because it
is a way into the whole network and not only into the lab.
