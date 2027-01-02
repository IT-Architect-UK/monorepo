"""A stand-in for OPNsense 26.7, as far as the VPN needs one.

Its answers, field names and refusals follow the source of OPNsense 26.7.10
(the Wireguard, Firewall and Core API controllers and their models).
"""

import base64
import copy
import re
import uuid

CONFIG = """<?xml version="1.0"?>
<opnsense>
  <interfaces>
    <wan><if>pppoe1</if><descr>WAN</descr><ipaddr>pppoe</ipaddr></wan>
    <opt1><descr>VLAN8</descr><ipaddr>192.168.8.1</ipaddr><subnet>24</subnet></opt1>
  </interfaces>
  <virtualip>
    <vip><interface>wan</interface><mode>ipalias</mode><subnet>8.8.4.1</subnet><subnet_bits>32</subnet_bits></vip>
    <vip><interface>wan</interface><mode>ipalias</mode><subnet>8.8.4.2</subnet><subnet_bits>32</subnet_bits></vip>
    <vip><interface>opt1</interface><mode>ipalias</mode><subnet>192.168.8.5</subnet><subnet_bits>32</subnet_bits></vip>
  </virtualip>
  <nat><rule><protocol>tcp</protocol><destination><network>8.8.4.1</network><port>443</port></destination></rule></nat>
  <staticroutes><route><network>172.20.0.0/16</network></route></staticroutes>
  <OPNsense><wireguard><server><servers/></server></wireguard>
    <OpenVPN><Instances><Instance><server>10.50.0.0/24</server></Instance></Instances></OpenVPN></OPNsense>
</opnsense>"""

FIELDS = {
    "server": {"enabled", "name", "pubkey", "privkey", "port", "mtu", "dns", "tunneladdress", "disableroutes", "peers"},
    "client": {"enabled", "name", "pubkey", "psk", "tunneladdress", "servers", "keepalive"},
    "alias": {"enabled", "name", "type", "content", "description"},
    "rule": {"enabled", "sequence", "action", "quick", "interface", "direction", "ipprotocol", "protocol", "source_net",
             "destination_net", "destination_port", "description", "received-on"},
}
LISTS = {"content", "interface", "action", "direction", "ipprotocol", "protocol", "servers", "type"}
ROUTES = {"wireguard/server": ("server", "Server"), "wireguard/client": ("client", "Client"),
          "firewall/alias": ("alias", "Item"), "firewall/filter": ("rule", "Rule")}


class Firewall:
    def __init__(self):
        self.objects = {kind: {} for kind in FIELDS}
        self.enabled = "0"
        self.groups = {"wan", "opt1"}      # the interfaces a rule may name
        self.running = {}                  # what WireGuard was last started with
        self.starts = True
        self.refuse = set()                # (method, path) prefixes that fail
        self.forbidden = set()             # path prefixes the API user may not use
        self.writes = []
        self.config = CONFIG
        self.old = False

    def state(self):
        return copy.deepcopy((self.objects, self.enabled, self.running))

    def call(self, method, path, body=None):
        path = path.split("?")[0]
        if any(path.startswith(p) for p in self.forbidden):
            return 403, {"status": 403, "message": "Forbidden"}
        if method == "POST":
            self.writes.append(path)
        if any(path.startswith(p) for p in self.refuse):
            return 200, {"result": "failed", "validations": {"some.field": "refused for the test"}}
        if path.startswith("core/backup/download"):
            return 200, self.config.encode()
        if path.startswith("core/backup/backups"):
            return 200, {"items": []}
        if path == "wireguard/general/get":
            return 200, {"general": {"enabled": self.enabled}}
        if path == "wireguard/general/set":
            self.enabled = body["general"]["enabled"]
            return 200, {"result": "saved"}
        if path == "wireguard/server/keyPair":
            return 200, {"privkey": "P" * 43 + "=", "pubkey": "S" * 43 + "=", "status": "ok"}
        if path == "wireguard/service/reconfigure":
            self.running = {}
            if self.enabled == "1":
                self.groups.add("wireguard")
                if self.starts:
                    self.running = copy.deepcopy(self.objects["server"])
            else:
                self.groups.discard("wireguard")
            return 200, {"result": "ok"}
        if path == "wireguard/service/show":
            rows = []
            for server in self.running.values():
                rows.append({"type": "interface", "if": "wg0", "public-key": server["pubkey"], "status": "up"})
                rows += [{"type": "peer", "if": "wg0", "public-key": self.objects["client"][p]["pubkey"]}
                         for p in filter(None, server.get("peers", "").split(",")) if p in self.objects["client"]]
            return 200, {"rows": rows}
        if path == "firewall/alias/reconfigure":
            return 200, {"status": "ok"}
        if path == "firewall/filter/apply":
            return 200, {"status": "OK\n\n"}
        return self.objects_call(method, path, body)

    def objects_call(self, method, path, body):
        base, action = "/".join(path.split("/")[:2]), path.split("/")[2:]
        kind, suffix = ROUTES[base]
        verb, key = action[0][:-len(suffix)], action[1] if len(action) > 1 else None
        assert action[0].endswith(suffix), path
        store = self.objects[kind]
        if verb == "search":
            return 200, {"rows": [dict(item, uuid=k) for k, item in store.items()]}
        if verb == "get":
            if key and key not in store:
                return 200, []
            item = store.get(key, {})
            shown = {f: self.show(f, self.servers_of(key) if f == "servers" else item.get(f, "")) for f in FIELDS[kind]}
            if kind == "rule" and self.old:
                del shown["received-on"]
            return 200, {kind: shown}
        assert method == "POST", path
        if verb == "del":
            if key not in store:
                return 200, {"result": "not found"}
            if kind == "client":
                self.set_servers(key, "")
            del store[key]
            return 200, {"result": "deleted"}
        item = dict(store.get(key, {}), **body[kind])
        if faults := self.faults(kind, item):
            return 200, {"result": "failed", "validations": faults}
        answer = {"result": "saved"}
        if verb == "add":
            key = answer["uuid"] = str(uuid.uuid4())
        if kind == "client":
            self.set_servers(key, body[kind].get("servers", ""))
            item.pop("servers", None)
        if kind == "alias":
            item["content"] = item["content"].replace("\n", ",")
        store[key] = item
        return 200, answer

    @staticmethod
    def show(field, value):
        if field not in LISTS:
            return value
        return dict({v: {"value": v, "selected": 1} for v in filter(None, value.split(","))}, other={"value": "x", "selected": 0})

    def servers_of(self, peer):
        return ",".join(k for k, s in self.objects["server"].items() if peer in s.get("peers", "").split(","))

    def set_servers(self, peer, servers):
        for key, server in self.objects["server"].items():
            peers = [p for p in server.get("peers", "").split(",") if p and p != peer]
            server["peers"] = ",".join(peers + ([peer] if key in servers.split(",") else []))

    def faults(self, kind, item):
        faults = {"%s.%s" % (kind, f): "unknown field" for f in set(item) - FIELDS[kind]}
        if kind == "rule":
            aliases = {a["name"] for a in self.objects["alias"].values()}
            if item["interface"] not in self.groups:
                faults["rule.interface"] = "Option not in list."
            for field in ("source_net", "destination_net"):
                if item[field] != "any" and item[field] not in aliases and not re.fullmatch(r"[\d.]+(/\d+)?", item[field]):
                    faults["rule." + field] = "%s is not a valid source IP address or alias." % item[field]
            if item["destination_port"] and item["protocol"] not in ("TCP", "UDP", "TCP/UDP"):
                faults["rule.destination_port"] = "Destination ports are only valid for tcp or udp type rules."
        if kind in ("server", "client"):
            if not re.fullmatch(r"[0-9a-zA-Z._\-]{1,64}", item["name"]):
                faults[kind + ".name"] = "Should be a string between 1 and 64 characters."
            if len(base64.b64decode(item["pubkey"])) != 32 or "/" not in item["tunneladdress"]:
                faults[kind + ".pubkey"] = "not valid"
        return faults
