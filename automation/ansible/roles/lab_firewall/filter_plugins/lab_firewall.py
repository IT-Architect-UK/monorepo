"""
lab_firewall.py - turn the lab firewall policy into OPNsense objects.

The role keeps all of its logic here, in plain Python that the unit tests in
../tests can exercise without a firewall, and keeps the YAML tasks to simple
API calls.

Two filters:

  lab_firewall_plan(policy, servers, settings)
      Reads the policy (infrastructure/testlab/data/firewall-policy.yml), the
      lab server CSV rows and a few lab settings, and returns every OPNsense
      object the lab needs: categories, aliases and rules, each with the exact
      payload the OPNsense API expects.

  lab_firewall_diff(desired, existing, key, prefix)
      Compares what the plan wants with what OPNsense has, and returns what to
      add, update and delete. Only objects whose key starts with the lab prefix
      are ever considered, so nothing outside the lab can be touched.

How changes are detected: every alias and rule carries a short fingerprint of
its own settings at the end of its description ("... #1a2b3c4d"). If the
fingerprint on the firewall matches the plan, the object is left alone; if it
differs, the object is rewritten. No field-by-field comparison is needed, and a
run with no policy change makes no API writes at all.
"""

import hashlib
import ipaddress
import json
import re

# Separator between a description and its fingerprint.
FINGERPRINT_MARK = " #"

# Private address space, used for the "internet" destination (anything that
# is NOT one of these).
PRIVATE_NETWORKS = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]

# OS names in the server CSVs that count as Windows. Everything else is Linux.
WINDOWS_MARKERS = ("windows",)

# OPNsense protocol names, per protocol key used in the policy.
PROTOCOLS = {"tcp": "TCP", "udp": "UDP", "icmp": "ICMP"}

# What OPNsense accepts (AliasNameField.php and DescriptionField.php in its
# source): an alias name of at most 31 characters, and a description of one
# line and at most 255 bytes.
LONGEST_ALIAS_NAME = 31
ALIAS_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9][A-Za-z0-9_]*|[A-Za-z][A-Za-z0-9_]*")
LONGEST_DESCRIPTION = 255


# ── Small helpers ─────────────────────────────────────────────────────────────

def _fingerprint(payload):
    """A short, stable hash of a payload (key order does not matter)."""
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def _slug(text):
    """'Domain Controller' -> 'DOMAIN_CONTROLLER' (safe in an alias name)."""
    return re.sub(r"[^A-Za-z0-9]+", "_", str(text)).strip("_").upper()


def _alias_name(prefix, *parts):
    """The alias name for these parts, shortened if OPNsense would refuse it.

    Only a name that is too long changes: its longest part is cut, and ends in
    four characters worked out from the full name, so that two long names that
    start alike stay different and a name is the same on every run. The alias
    description still holds the full wording.
    """
    parts = [_slug(p) for p in parts]
    full = prefix + "_".join(parts)
    excess = len(full) - LONGEST_ALIAS_NAME
    if excess <= 0:
        return full
    mark = "_" + hashlib.sha256(full.encode("utf-8")).hexdigest()[:4].upper()
    longest = max(range(len(parts)), key=lambda i: len(parts[i]))
    keep = len(parts[longest]) - excess - len(mark)
    if keep < 1:
        raise ValueError("lab_firewall_prefix '%s' is too long: it leaves no room for the alias %s"
                         % (prefix, "_".join(parts)))
    parts[longest] = parts[longest][:keep].rstrip("_") + mark
    return prefix + "_".join(parts)


def _expand_range(start, end):
    """Every address from start to end, inclusive, as strings."""
    first = int(ipaddress.ip_address(start))
    last = int(ipaddress.ip_address(end))
    if last < first:
        raise ValueError("Range end %s is before its start %s" % (end, start))
    return [str(ipaddress.ip_address(n)) for n in range(first, last + 1)]


def _as_list(value):
    """Accept a single value or a list, and always return a list."""
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _os_family(os_name):
    os_name = str(os_name).lower()
    return "windows" if any(m in os_name for m in WINDOWS_MARKERS) else "linux"


def _port_entry(port):
    """OPNsense writes port ranges as 'low:high'; accept 'low-high' too."""
    return str(port).replace("-", ":")


# ── The plan ──────────────────────────────────────────────────────────────────

def lab_firewall_plan(policy, servers, settings):
    """
    Build every lab object for OPNsense.

    policy    the parsed firewall-policy.yml
    servers   CSV rows (dicts with at least ip_address, os and role)
    settings  dict with: prefix, ranges (list of [start, end]), admin_networks,
              upstream_dns, vcenter, seed_host, sequence_start, and optionally
              services: service groups whose ports come from lab settings
              (they replace the policy's entry of the same name)
    """
    prefix = settings["prefix"]

    def name(*parts):
        return prefix + "_".join(_slug(p) for p in parts)

    aliases = {}

    def add_alias(alias_name, alias_type, content, description):
        if alias_name in aliases:
            raise ValueError("'%s' and '%s' would both be the alias %s. Rename one of them"
                             % (aliases[alias_name]["description"], description, alias_name))
        content = sorted(set(str(c) for c in content), key=_sort_key)
        aliases[alias_name] = {
            "name": alias_name,
            "type": alias_type,
            "content": content,
            "description": description,
        }

    # Groups of servers, built from the CSVs: one per OS family and one per role.
    # Every family and every role in the policy gets an alias even when no
    # server is in it yet, so rules can be written before the servers exist.
    by_group = {}
    for family in ("windows", "linux"):
        by_group["os_" + family] = []
    for row in servers:
        address = str(row["ip_address"]).strip()
        by_group.setdefault("os_" + _os_family(row["os"]), []).append(address)
        by_group.setdefault("role_" + str(row["role"]).strip().lower(), []).append(address)
    for group in policy.get("groups", {}).get("roles", []):
        by_group.setdefault("role_" + str(group).lower(), [])

    endpoints = {}
    for group, members in by_group.items():
        kind, _, label = group.partition("_")
        alias_name = _alias_name(prefix, "GRP", kind, label)
        add_alias(alias_name, "host", members,
                  "Lab servers: %s %s" % ("OS" if kind == "os" else "role", label))
        endpoints[group] = {"net": alias_name, "not": False}

    # Named networks from the lab settings.
    lab_addresses = []
    for start, end in settings["ranges"]:
        lab_addresses.extend(_expand_range(start, end))
    named = {
        "lab": ("host", lab_addresses, "Every address the lab may use"),
        "admin": ("network", _as_list(settings["admin_networks"]), "Admin networks that manage the lab"),
        "upstream_dns": ("host", _as_list(settings["upstream_dns"]), "DNS servers outside the lab"),
        "vcenter": ("host", _as_list(settings["vcenter"]), "vCenter that hosts the lab"),
        "seed": ("host", _as_list(settings["seed_host"]), "Seed store outside the lab"),
        "private": ("network", PRIVATE_NETWORKS, "Private address space"),
    }
    for key, (alias_type, content, description) in named.items():
        alias_name = _alias_name(prefix, "NET", key)
        add_alias(alias_name, alias_type, content, description)
        endpoints[key] = {"net": alias_name, "not": False}
    # "internet" means "not a private address".
    endpoints["internet"] = {"net": endpoints["private"]["net"], "not": True}

    # Service groups: one port alias per protocol that has ports.
    services = dict(policy.get("services", {}))
    services.update(settings.get("services") or {})
    service_parts = {}
    for svc, spec in services.items():
        parts = []
        for proto in ("tcp", "udp"):
            ports = _as_list(spec.get(proto))
            if ports:
                alias_name = _alias_name(prefix, "SVC", svc, proto)
                add_alias(alias_name, "port", [_port_entry(p) for p in ports],
                          "%s (%s)" % (spec.get("description", svc), proto.upper()))
                parts.append((proto, alias_name))
        if spec.get("icmp"):
            parts.append(("icmp", ""))
        if not parts:
            raise ValueError("Service %s has no tcp, udp or icmp entry" % svc)
        service_parts[svc] = parts

    # Categories: one per rule group, so rules can be filtered in the GUI.
    categories = []
    rules = []
    sequence = int(settings.get("sequence_start", 1000))
    for group in policy.get("rule_groups", []):
        category = name(group["name"])
        categories.append({"key": category,
                           "payload": {"name": category, "color": "", "auto": "0"}})
        for rule in group.get("rules", []):
            sources = _resolve(rule["from"], endpoints, "from", rule)
            targets = _resolve(rule["to"], endpoints, "to", rule)
            for svc in _as_list(rule["services"]):
                if svc not in service_parts:
                    raise ValueError("Rule '%s' uses unknown service '%s'"
                                     % (rule["description"], svc))
                for proto, port_alias in service_parts[svc]:
                    for src in sources:
                        for dst in targets:
                            sequence += 1
                            payload = {
                                "enabled": "1",
                                "sequence": str(sequence),
                                "action": "pass",
                                "quick": "1",
                                "interface": "",
                                "direction": "in",
                                "ipprotocol": "inet",
                                "protocol": PROTOCOLS[proto],
                                "source_net": src["net"],
                                "source_not": "0",
                                "destination_net": dst["net"],
                                "destination_not": "1" if dst["not"] else "0",
                                "destination_port": port_alias,
                                "log": "0",
                            }
                            label = PROTOCOLS[proto] if svc == proto else "%s %s" % (svc, PROTOCOLS[proto])
                            text = "%s: %s, %s" % (category, rule["description"], label)
                            if len(sources) > 1 or len(targets) > 1:
                                text += " (%s to %s)" % (src["ref"], dst["ref"])
                            rules.append({
                                "key": text,
                                "category": category,
                                "payload": payload,
                                "description": text + FINGERPRINT_MARK
                                + _fingerprint([payload, category]),
                            })

    alias_list = []
    for alias in sorted(aliases.values(), key=lambda a: a["name"]):
        alias_list.append({
            "key": alias["name"],
            "payload": {
                "enabled": "1",
                "name": alias["name"],
                "type": alias["type"],
                "content": "\n".join(alias["content"]),
                "description": alias["description"] + FINGERPRINT_MARK
                + _fingerprint(alias),
            },
        })

    _check_objects(categories, alias_list, rules)
    return {"categories": categories, "aliases": alias_list, "rules": rules}


def _check_objects(categories, aliases, rules):
    """Stop, naming every fault, if OPNsense would refuse any of these objects.

    The firewall checks each object only as it is added, by which time others
    are already on it. Here nothing has been changed yet.
    """
    problems = []
    for alias in aliases:
        name = alias["key"]
        if len(name) > LONGEST_ALIAS_NAME or not ALIAS_NAME.fullmatch(name):
            problems.append("%s is not a name OPNsense accepts for an alias" % name)
    for kind, objects in (("rule group", categories), ("rule", rules)):
        keys = [item["key"] for item in objects]
        problems += ["there is more than one %s '%s'" % (kind, key)
                     for key in sorted(set(keys)) if keys.count(key) > 1]
    for item in aliases + rules:
        text = _final_description(item)
        if len(text.encode("utf-8")) > LONGEST_DESCRIPTION or len(text.splitlines()) > 1:
            problems.append("the description of '%s' is not one line of at most %d characters"
                            % (item["key"], LONGEST_DESCRIPTION))
    if problems:
        raise ValueError("OPNsense would refuse the lab firewall policy: " + "; ".join(problems))


def _resolve(refs, endpoints, side, rule):
    resolved = []
    for ref in _as_list(refs):
        if ref not in endpoints:
            raise ValueError("Rule '%s' has unknown '%s' endpoint '%s'. Known: %s"
                             % (rule["description"], side, ref, ", ".join(sorted(endpoints))))
        resolved.append(dict(endpoints[ref], ref=ref))
    return resolved


def _sort_key(value):
    """Sort ports and addresses numerically, anything else (names) as text."""
    first = value.split(":")[0]
    if first.isdigit():
        return (0, int(first), value)
    try:
        return (1, int(ipaddress.ip_network(value, strict=False).network_address), value)
    except ValueError:
        return (2, 0, value)


# ── The diff ──────────────────────────────────────────────────────────────────

def lab_firewall_diff(desired, existing, key_field, prefix):
    """
    desired    list of plan entries, each with 'key' and the final description
               (rules and aliases) or just 'key' (categories)
    existing   rows from an OPNsense search call (dicts with 'uuid' and the
               key field)
    key_field  'name' for aliases and categories, 'description' for rules
    prefix     only existing rows whose key starts with this are considered

    Returns {'add': [...], 'change': [...], 'delete': [...], 'unchanged': [...]}.
    Changes and deletes carry the existing row's uuid.
    """
    def key_of(row):
        value = str(row.get(key_field, ""))
        return value.split(FINGERPRINT_MARK)[0] if key_field == "description" else value

    ours = {}
    for row in existing:
        if key_of(row).startswith(prefix):
            ours.setdefault(key_of(row), []).append(row)

    result = {"add": [], "change": [], "delete": [], "unchanged": []}
    for item in desired:
        rows = ours.pop(item["key"], [])
        if not rows:
            result["add"].append(item)
            continue
        current, duplicates = rows[0], rows[1:]
        result["delete"].extend(duplicates)
        wanted = _final_description(item)
        if wanted is None or str(current.get("description", "")) == wanted:
            result["unchanged"].append(dict(item, uuid=current["uuid"]))
        else:
            result["change"].append(dict(item, uuid=current["uuid"]))
    for rows in ours.values():
        result["delete"].extend(rows)
    return result


def _final_description(item):
    if "description" in item:
        return item["description"]
    if "payload" in item and "description" in item["payload"]:
        return item["payload"]["description"]
    return None


class FilterModule(object):
    def filters(self):
        return {
            "lab_firewall_plan": lab_firewall_plan,
            "lab_firewall_diff": lab_firewall_diff,
        }
