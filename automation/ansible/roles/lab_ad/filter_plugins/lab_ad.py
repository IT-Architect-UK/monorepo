"""Filters for the lab_ad role.

lab_ad_reverse_zone turns an IPv4 network into the name of its reverse
lookup zone, e.g. "192.168.8.0/24" -> "8.168.192.in-addr.arpa".
lab_ad_domain_dn turns a DNS domain into an LDAP distinguished name, e.g.
"testlab.private" -> "DC=testlab,DC=private".
"""

import ipaddress

# Plain ValueError, not ValueError, so the unit tests run without
# Ansible installed. Ansible shows the message either way.


def lab_ad_reverse_zone(network):
    """Return the reverse lookup zone for an IPv4 network on an octet boundary."""
    try:
        net = ipaddress.IPv4Network(str(network), strict=False)
    except ValueError as err:
        raise ValueError(f"lab_ad_reverse_zone: {network!r} is not an IPv4 network: {err}")
    if net.prefixlen not in (8, 16, 24):
        raise ValueError(
            f"lab_ad_reverse_zone: {network} is a /{net.prefixlen}; "
            "reverse zones here need a /8, /16 or /24 network.")
    octets = str(net.network_address).split(".")[: net.prefixlen // 8]
    return ".".join(reversed(octets)) + ".in-addr.arpa"


def lab_ad_domain_dn(domain):
    """Return the distinguished name of a DNS domain."""
    labels = [label for label in str(domain).strip(".").split(".") if label]
    if not labels:
        raise ValueError(f"lab_ad_domain_dn: {domain!r} is not a domain name")
    return ",".join(f"DC={label}" for label in labels)


class FilterModule:
    """Register the filters with Ansible."""

    def filters(self):
        return {
            "lab_ad_reverse_zone": lab_ad_reverse_zone,
            "lab_ad_domain_dn": lab_ad_domain_dn,
        }
