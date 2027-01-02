"""
lab_vpn_core.py - a WireGuard VPN on OPNsense, through its REST API.

All the logic of the lab_vpn module, in plain Python: nothing here imports
Ansible or opens a connection, so the unit tests in ../tests run it against a
stand-in firewall.

How it stays safe on a router that other people depend on:

  - Everything is checked before the first change: the firewall's version, the
    API user's rights, and that the VPN's addresses and port are free.
  - Only the objects named below are ever read for changes, edited or deleted.
  - Every change first notes how to undo it. If one fails, they are undone in
    reverse order. The firewall's own history is not used for that: it can be
    set to keep only a handful of entries, and every API call adds one.
"""

import ipaddress
import re
import xml.etree.ElementTree as ElementTree

# The names of everything this creates on the firewall.
INSTANCE = "home-vpn"
ALIAS = "HOME_VPN_NETWORKS"
CONNECT = "HOME_VPN: connect from the internet"
REACH = "HOME_VPN: VPN to the home and lab networks"
NAMES = "HOME_VPN: VPN to DNS on the firewall"
RULES = (CONNECT, REACH, NAMES)

# OPNsense's own name for the group of all WireGuard interfaces.
WIREGUARD = "wireguard"

# 26.7.2 fixed a flaw that let forged traffic into a tunnel. The API user may not
# read the version, but this field of a firewall rule is new in 26.7.3.
NEW_ENOUGH_FIELD = "received-on"

# What OPNsense accepts as the name of a peer.
DEVICE_NAME = re.compile(r"[0-9a-zA-Z._-]{1,64}")
PUBLIC_KEY = re.compile(r"[A-Za-z0-9+/]{43}=")

# For each kind of object: where its API is, what its calls end in, and the name
# of the object in a request.
KINDS = {
    "instance": ("wireguard/server", "Server", "server"),
    "peer": ("wireguard/client", "Client", "client"),
    "alias": ("firewall/alias", "Item", "alias"),
    "rule": ("firewall/filter", "Rule", "rule"),
}


class VpnError(Exception):
    """Something to tell the person. Nothing was changed, unless it says so."""


class Refused(VpnError):
    """The firewall did not accept a change, so it did not make it."""


# ── What the firewall already has ─────────────────────────────────────────────

class Configuration:
    """The parts of config.xml that decide which addresses and port are free."""

    def __init__(self, text):
        self.root = ElementTree.fromstring(text)

    def networks(self):
        """Every network in use, as (network, what uses it)."""
        found = []

        def add(address, what):
            for part in re.split(r"[,\s]+", address or ""):
                try:
                    found.append((ipaddress.ip_network(part, strict=False), what))
                except ValueError:
                    pass  # empty, a name, or "dhcp"

        for port in self.root.iterfind("interfaces/*"):
            size = port.findtext("subnet")
            if size:
                add("%s/%s" % (port.findtext("ipaddr"), size), port.findtext("descr") or port.tag)
        for route in self.root.iter("route"):
            add(route.findtext("network"), "a static route")
        for path in ("openvpn//tunnel_network", "OPNsense/OpenVPN//server"):  # old and new
            for tunnel in self.root.iterfind(path):
                add(tunnel.text, "OpenVPN")
        for instance in self.root.iterfind("OPNsense/wireguard/server/servers/server"):
            if instance.findtext("name") != INSTANCE:
                add(instance.findtext("tunneladdress"), "WireGuard %s" % instance.findtext("name"))
        return found

    def port_user(self, port):
        """The other WireGuard instance on this port, if there is one."""
        for instance in self.root.iterfind("OPNsense/wireguard/server/servers/server"):
            if instance.findtext("name") != INSTANCE and instance.findtext("port") == str(port):
                return instance.findtext("name")
        return None

    def public_addresses(self):
        """The fixed public addresses of the firewall, those no port forward uses first."""
        wan = self.root.find("interfaces/wan")
        candidates = [wan.findtext("ipaddr")] if wan is not None else []
        candidates += [vip.findtext("subnet") for vip in self.root.iterfind("virtualip/vip")
                       if vip.findtext("interface") == "wan" and vip.findtext("mode") == "ipalias"]
        forwarded = {(rule.findtext("destination/network") or rule.findtext("destination/address") or "").split("/")[0]
                     for rule in self.root.iterfind("nat/rule")}
        public = set()
        for candidate in candidates:
            try:
                address = ipaddress.ip_address(candidate or "")
            except ValueError:
                continue
            if address.version == 4 and address.is_global:
                public.add(address)
        return [str(address) for address in sorted(public, key=lambda a: (str(a) in forwarded, a))]


# ── The firewall's objects ────────────────────────────────────────────────────

def flat(value):
    """A field as the API takes it. It gives a list of choices, some selected, for many fields."""
    if isinstance(value, dict):
        return ",".join(sorted(key for key, choice in value.items()
                               if isinstance(choice, dict) and str(choice.get("selected")) in ("1", "True")))
    return str(value)


def same(have, want):
    """Do two fields say the same? Lists may be in any order."""
    return sorted(re.split(r"[,\n]", flat(have))) == sorted(re.split(r"[,\n]", want))


class Firewall:
    """Creates, changes and deletes objects, and can undo what it did."""

    def __init__(self, call, preview=False):
        self.call = call          # call(method, path, body=None) -> (HTTP status, answer)
        self.preview = preview    # only say what would change
        self.changes = []
        self.undo = []            # (what, function), in the order the changes were made

    def get(self, path):
        status, answer = self.call("GET", path)
        if status != 200:
            raise VpnError("The firewall answered HTTP %s to %s" % (status, path))
        return answer

    def post(self, path, body=None, expect=None):
        status, answer = self.call("POST", path, body or {})
        result = answer.get("result") if isinstance(answer, dict) else None
        if status != 200 or (expect and result != expect):
            faults = answer.get("validations") if isinstance(answer, dict) else None
            reason = "; ".join("%s: %s" % item for item in sorted(faults.items())) if faults else "HTTP %s, %s" % (
                status, result or "no result")
            # Any other answer, such as a gateway error, does not say whether the change was made.
            raise (Refused if status == 200 else VpnError)("The firewall refused %s (%s)" % (path, reason))
        return answer

    def find(self, kind, name):
        """The ID of the object with this name or, for a rule, this description."""
        base, _, _ = KINDS[kind]
        field = "description" if kind == "rule" else "name"
        rows = self.get("%s/search%s?current=1&rowCount=-1" % (base, KINDS[kind][1])).get("rows", [])
        return next((row["uuid"] for row in rows if row.get(field) == name), None)

    def read(self, kind, uuid):
        base, suffix, field = KINDS[kind]
        return self.get("%s/get%s/%s" % (base, suffix, uuid))[field]

    def change(self, undo, path, body):
        """Make one change, and keep how to undo it unless the firewall did not make it."""
        self.undo.append(undo)
        try:
            return self.post(path, body, "saved")
        except Refused:
            self.undo.pop()
            raise

    def ensure(self, kind, name, wanted):
        """Make the object match. Returns its ID, or None for one that a preview would create."""
        base, suffix, field = KINDS[kind]
        uuid = self.find(kind, name)
        if not uuid:
            self.changes.append("add %s %s" % (kind, name))
            if self.preview:
                return None
            # Undone by name: without an answer, there is no ID.
            return self.change(("remove %s %s" % (kind, name), lambda: self.delete(kind, name)),
                               "%s/add%s" % (base, suffix), {field: wanted})["uuid"]
        have = self.read(kind, uuid)
        before = {key: flat(have.get(key, "")) for key, value in wanted.items() if not same(have.get(key, ""), value)}
        if before:
            self.changes.append("change %s %s (%s)" % (kind, name, ", ".join(sorted(before))))
            if not self.preview:
                # A peer that is saved without its instance is taken out of it.
                keep = {"servers": flat(have.get("servers", ""))} if kind == "peer" else {}
                if kind == "alias" and "content" in before:
                    before["content"] = before["content"].replace(",", "\n")
                path = "%s/set%s/%s" % (base, suffix, uuid)
                self.change(("put %s %s back" % (kind, name),
                             lambda: self.post(path, {field: dict(keep, **before)}, "saved")), path, {field: wanted})
        return uuid

    def delete(self, kind, name):
        base, suffix, _ = KINDS[kind]
        uuid = self.find(kind, name)
        if uuid:
            self.changes.append("delete %s %s" % (kind, name))
            if not self.preview:
                self.post("%s/del%s/%s" % (base, suffix, uuid), expect="deleted")

    def switch(self, on):
        """Turn WireGuard as a whole on or off."""
        if self.is_on() == on:
            return
        self.changes.append("turn WireGuard %s" % ("on" if on else "off"))
        if not self.preview:
            path, field = "wireguard/general/set", "general"
            self.change(("turn WireGuard %s again" % ("off" if on else "on"),
                         lambda: self.post(path, {field: {"enabled": "0" if on else "1"}}, "saved")),
                        path, {field: {"enabled": "1" if on else "0"}})

    def is_on(self):
        return flat(self.get("wireguard/general/get")["general"]["enabled"]) == "1"

    def load_wireguard(self):
        self.post("wireguard/service/reconfigure", expect="ok")

    def load_rules(self):
        self.post("firewall/alias/reconfigure")
        self.post("firewall/filter/apply")

    def undo_all(self):
        """Undo every change, newest first. Returns what could not be undone."""
        left = []
        for what, function in reversed(self.undo):
            try:
                function()
            except VpnError as error:
                left.append("%s: %s" % (what, error))
        for what, function in (("load the rules", self.load_rules), ("load WireGuard", self.load_wireguard)):
            try:
                function()
            except VpnError as error:
                left.append("%s: %s" % (what, error))
        return left


# ── The VPN ───────────────────────────────────────────────────────────────────

def check_access(call):
    """Stop unless the API user may do all of this, on a version that is safe to use."""
    needs = (
        ("wireguard/general/get", "VPN: WireGuard: Configuration"),
        ("firewall/alias/searchItem?current=1&rowCount=1", "Firewall: Alias: Edit"),
        ("firewall/filter/getRule", "Firewall: Rules [new]"),
        ("core/backup/backups/this", "Diagnostics: Configuration History"),
    )
    missing = []
    for path, privilege in needs:
        status, answer = call("GET", path)
        if status == 401:
            raise VpnError("OPNsense refused the API key (HTTP 401)")
        if status != 200:
            missing.append("%s (HTTP %s)" % (privilege, status))
        elif path == "firewall/filter/getRule" and NEW_ENOUGH_FIELD not in answer.get("rule", {}):
            raise VpnError("This OPNsense is older than 26.7.3. Update it first: 26.7.2 fixed a flaw in WireGuard "
                           "that could let forged traffic into a tunnel")
    if missing:
        raise VpnError("The API user cannot use: %s. In OPNsense, System > Access > Users > (the API user) > "
                       "Effective Privileges, add what is named here, then run this again" % "; ".join(missing))


def check_free(configuration, network, port):
    for used, what in configuration.networks():
        if used.version == network.version and used.prefixlen and used.overlaps(network):
            raise VpnError("The VPN network %s overlaps %s (%s). Set lab_vpn_network to a free one" % (network, used, what))
    other = configuration.port_user(port)
    if other:
        raise VpnError("WireGuard %s already uses UDP port %s. Set lab_vpn_port to another" % (other, port))


def choose_public_address(configuration, wanted, current):
    """The address to connect to: the setting, else the one in use already, else the best of the firewall's own."""
    own = configuration.public_addresses()
    if wanted:
        if own and wanted not in own:
            raise VpnError("lab_vpn_public_address is not a fixed public address of this firewall")
        return wanted
    if current in own:
        return current
    if not own:
        raise VpnError("The firewall's settings show no fixed public address. Set lab_vpn_public_address in local.yml")
    return own[0]


def peers_of(firewall, instance):
    """The devices of this VPN: name -> (ID, address)."""
    rows = firewall.get("wireguard/client/searchClient?current=1&rowCount=-1").get("rows", [])
    found = {}
    for row in rows:
        peer = firewall.read("peer", row["uuid"])
        if instance and instance in flat(peer.get("servers", "")).split(","):
            found[flat(peer["name"])] = (row["uuid"], flat(peer["tunneladdress"]).split("/")[0])
    return found


def free_address(network, used):
    hosts = network.hosts()
    next(hosts)  # the firewall's own
    for address in hosts:
        if str(address) not in used:
            return str(address)
    raise VpnError("There is no free address left in %s" % network)


def halves(networks):
    """Each network as two halves.

    A route to half a network beats one to the whole of it, so home still wins
    when the place being visited uses the same addresses.
    """
    return [str(half) for network in networks
            for half in (network.subnets() if network.prefixlen < network.max_prefixlen else [network])]


def set_up(firewall, configuration, settings):
    """Make the firewall match the settings, and add or renew one device if named.

    settings: network, port, mtu, reach (networks), public_address, device and
    public_key (both empty to leave the devices alone).
    Returns what the device needs to connect.
    """
    network = ipaddress.ip_network(settings["network"])
    reach = [ipaddress.ip_network(item) for item in settings["reach"]]
    port, device, public_key = str(settings["port"]), settings.get("device"), settings.get("public_key")
    if device and not DEVICE_NAME.fullmatch(device):
        raise VpnError("'%s' is not a name OPNsense accepts for a device" % device)
    if device and not PUBLIC_KEY.fullmatch(public_key or ""):
        raise VpnError("The public key of %s is not a WireGuard key" % device)
    check_free(configuration, network, port)

    rule = firewall.find("rule", CONNECT)
    current = flat(firewall.read("rule", rule)["destination_net"]) if rule else ""
    public_address = choose_public_address(configuration, settings.get("public_address"), current)
    gateway = str(next(network.hosts()))

    try:
        wanted = {"enabled": "1", "name": INSTANCE, "port": port, "mtu": str(settings["mtu"]),
                  "tunneladdress": "%s/%s" % (gateway, network.prefixlen), "disableroutes": "0"}
        instance = firewall.find("instance", INSTANCE)
        if instance or firewall.preview:
            firewall.ensure("instance", INSTANCE, wanted)
        else:
            pair = firewall.get("wireguard/server/keyPair")
            instance = firewall.ensure("instance", INSTANCE, dict(wanted, pubkey=pair["pubkey"], privkey=pair["privkey"]))

        address = ""
        if device:
            peers = peers_of(firewall, instance)
            address = peers[device][1] if device in peers else free_address(network, [p[1] for p in peers.values()])
            firewall.ensure("peer", device, {
                "enabled": "1", "name": device, "pubkey": public_key, "tunneladdress": address + "/32",
                "servers": instance or ""})
        firewall.switch(True)
        if firewall.changes and not firewall.preview:
            # Before the rules: this makes the WireGuard interface group they name.
            firewall.load_wireguard()

        firewall.ensure("alias", ALIAS, {
            "enabled": "1", "name": ALIAS, "type": "network", "content": "\n".join(str(n) for n in reach),
            "description": "What devices on the VPN may reach"})
        common = {"enabled": "1", "action": "pass", "quick": "1", "direction": "in", "ipprotocol": "inet"}
        firewall.ensure("rule", CONNECT, dict(
            common, description=CONNECT, sequence="900", interface="wan", protocol="UDP",
            source_net="any", destination_net=public_address, destination_port=port))
        firewall.ensure("rule", REACH, dict(
            common, description=REACH, sequence="901", interface=WIREGUARD, protocol="any",
            source_net=str(network), destination_net=ALIAS, destination_port=""))
        firewall.ensure("rule", NAMES, dict(
            common, description=NAMES, sequence="902", interface=WIREGUARD, protocol="TCP/UDP",
            source_net=str(network), destination_net=gateway, destination_port="53"))
        if firewall.changes and not firewall.preview:
            firewall.load_rules()
    except VpnError as error:
        raise undone(firewall, error) from error

    return {
        "address": address, "dns": gateway, "mtu": str(settings["mtu"]), "endpoint": "%s:%s" % (public_address, port),
        "server_key": flat(firewall.read("instance", instance)["pubkey"]) if instance else "",
        "allowed": halves([network, *reach]), "devices": sorted(peers_of(firewall, instance)),
    }


def undone(firewall, error):
    """Undo everything, and the error to report."""
    if not firewall.undo:
        return VpnError("%s. Nothing was changed" % error)
    left = firewall.undo_all()
    if left:
        return VpnError("%s. Not everything could be undone: %s. The firewall's configuration from before this run "
                        "is in the backup folder" % (error, "; ".join(left)))
    return VpnError("%s. Every change of this run was undone" % error)


def is_running(firewall, device):
    """Does the firewall say the VPN is up, and know the device's present key?"""
    instance = firewall.find("instance", INSTANCE)
    key = flat(firewall.read("instance", instance)["pubkey"])
    rows = firewall.get("wireguard/service/show").get("rows", [])
    interface = next((row["if"] for row in rows if row.get("type") == "interface" and row.get("public-key") == key
                      and row.get("status") == "up"), None)
    if not interface or not device:
        return bool(interface)
    peer = flat(firewall.read("peer", firewall.find("peer", device))["pubkey"])
    return any(row.get("type") == "peer" and row.get("if") == interface and row.get("public-key") == peer for row in rows)


def remove_device(firewall, device):
    """Shut one device out."""
    if device not in peers_of(firewall, firewall.find("instance", INSTANCE)):
        raise VpnError("The VPN has no device called %s. Nothing was changed" % device)
    firewall.delete("peer", device)
    if not firewall.preview:
        firewall.load_wireguard()


def remove_all(firewall):
    """Take the VPN off the firewall. The rules go first, so that it closes at once. Safe to run again."""
    for name in RULES:
        firewall.delete("rule", name)
    firewall.delete("alias", ALIAS)
    if firewall.changes and not firewall.preview:
        firewall.load_rules()
    for device in sorted(peers_of(firewall, firewall.find("instance", INSTANCE))):
        firewall.delete("peer", device)
    firewall.delete("instance", INSTANCE)
    rows = firewall.get("wireguard/server/searchServer?current=1&rowCount=-1").get("rows", [])
    if firewall.changes and not any(row.get("name") != INSTANCE for row in rows):
        firewall.switch(False)
    if firewall.changes and not firewall.preview:
        firewall.load_wireguard()
