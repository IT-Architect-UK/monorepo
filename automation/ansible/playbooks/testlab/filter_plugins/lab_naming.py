"""Server names for the test lab, worked out from a naming standard.

resource-servers.csv says what each server is; the lab_naming_* settings in
group_vars say how a name is put together. This file joins the two, for the
playbooks (as the lab_server_names filter) and for the launcher, which imports
it directly. That is why it uses nothing but the standard library.
"""

import re
import string

# A Windows computer name can be no longer. Every server keeps to it, so a
# server can change operating system without a second standard.
LONGEST_NAME = 15
PREFIX = "lab_naming_"
PARTS = {"prefix", "type", "environment", "role", "number"}
# What the os column has to contain for each type of server.
TYPES = {
    "windows": r"windows",
    "appliance": r"appliance",
    "linux": r"linux|rhel|red hat|centos|rocky|alma|ubuntu|debian|suse",
}


class NamingError(ValueError):
    """The names cannot be used. The message lists everything that is wrong."""


def server_type(os_name):
    """Which of TYPES an os column means, or None."""
    return next((name for name, words in TYPES.items() if re.search(words, os_name, re.IGNORECASE)), None)


def key(text):
    """The way a value is written in a setting's name: "Non-production" is non_production."""
    return re.sub(r"[^a-z0-9]+", "_", str(text).strip().lower())


def name_of(row, settings):
    """One server's name, in capitals. An exact name in the row wins over the standard."""
    if row.get("name"):
        return row["name"]

    def setting(name):
        value = settings.get(PREFIX + name)
        if value is None:
            raise NamingError(f"there is no setting {PREFIX}{name}")
        return str(value)

    def code(kind, value):
        found = settings.get(f"{PREFIX}{kind}_{key(value)}")
        if found is None:
            raise NamingError(f'{kind} "{value}" has no code: add {PREFIX}{kind}_{key(value)} to local.yml')
        return str(found)

    pattern = setting("pattern")
    try:
        used = {field for _, field, _, _ in string.Formatter().parse(pattern) if field is not None}
    except ValueError as error:
        raise NamingError(f"{PREFIX}pattern cannot be read: {error}") from None
    if used - PARTS:
        raise NamingError(f"{PREFIX}pattern has unknown parts: {', '.join(sorted(used - PARTS))}")

    kind = server_type(row.get("os", ""))
    if kind is None:
        raise NamingError(f'os "{row.get("os", "")}" is not Windows, Linux or an appliance')
    number, digits = str(row.get("number", "")), setting("number_digits")
    if not re.fullmatch(r"[0-9]+", number):
        raise NamingError(f'number "{number}" is not a number')
    if not re.fullmatch(r"[0-9]+", digits):
        raise NamingError(f'{PREFIX}number_digits "{digits}" is not a number')
    return pattern.format(
        prefix=setting("prefix"),
        type=code("type", kind),
        environment=code("environment", row.get("environment") or setting("environment")),
        role=code("role", row.get("role", "")),
        number=number.zfill(int(digits)),
    ).upper()


def faults(name):
    """What is wrong with a name, as a list of short sentences."""
    found = []
    if len(name) > LONGEST_NAME:
        found.append(f"has {len(name)} characters, and Windows allows {LONGEST_NAME}")
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?", name):
        found.append("may hold only letters, digits and hyphens, and must start and end with a letter or digit")
    if name.isdigit():
        found.append("must not be all digits")
    return found


def server_names(rows, settings):
    """The server list with a hostname added to each row.

    Checks every row before it gives up, so that one run shows all the faults.
    """
    named, problems, taken = [], [], {}
    for line, row in enumerate(rows, start=2):  # line 1 of the file is the header
        where = f"line {line} ({row.get('role') or 'no role'})"
        try:
            name = name_of(row, settings)
        except NamingError as error:
            problems.append(f"{where}: {error}")
            continue
        problems += [f"{where}: the name {name} {fault}" for fault in faults(name)]
        for value in filter(None, (name.lower(), row.get("ip_address"))):
            if value in taken:
                problems.append(f"{where}: {value} is already used on {taken[value]}")
            taken.setdefault(value, where)
        named.append({**row, "hostname": name})
    if problems:
        raise NamingError("The server names cannot be used. In the server list: " + "; ".join(problems) + ".")
    return named


class FilterModule:
    """Makes the function available to playbooks."""

    def filters(self):
        return {"lab_server_names": server_names}
