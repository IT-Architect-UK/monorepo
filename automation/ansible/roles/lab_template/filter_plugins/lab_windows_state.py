"""
lab_windows_state.py - what did the template change in Windows?

Compares two lists made by files/Get-WindowsState.ps1: Windows as Setup leaves
it, and a server made from the finished template. Every difference must be on
the list of expected ones (lab_template_expected_differences), so nothing can
get into the template without being written down.

  stock | lab_windows_state_diff(now, expected)

returns a list of differences, each with:

  line     what differs, in one line: "added   service: VMTools = Auto | ..."
  why      the reason from the expected list, or "" if nothing explains it
"""

import re

SHOWN = 200  # characters of a value to show


def _short(value):
    value = str(value)
    return value if len(value) <= SHOWN else value[:SHOWN] + "..."


def lab_windows_state_diff(stock, now, expected):
    """Every difference between two states, with the reason for each."""
    before, after = stock["Items"], now["Items"]
    # An empty list would compare as "no differences".
    for name, state in (("stock", before), ("now", after)):
        kinds = {item.split(":", 1)[0] for item in state}
        missing = {"security", "audit", "firewall", "service", "feature"} - kinds
        if missing:
            raise ValueError("The %s list has no %s items: it was not read properly" % (name, ", ".join(sorted(missing))))

    def why(item):
        """The reason of the first rule that fits, or "" if none does."""
        for rule in expected:
            values = (before.get(item, ""), after.get(item, ""))
            if re.fullmatch(rule["item"], item) and all(
                    re.fullmatch(rule["values"], value) for value in values if "values" in rule):
                return rule["why"]
        return ""

    found = []
    for item in sorted(set(before) | set(after)):
        if before.get(item) == after.get(item):
            continue
        if item not in before:
            line = "added    %s = %s" % (item, _short(after[item]))
        elif item not in after:
            line = "removed  %s (was %s)" % (item, _short(before[item]))
        else:
            line = "changed  %s = %s (was %s)" % (item, _short(after[item]), _short(before[item]))
        found.append({"line": line, "why": why(item)})
    return found


class FilterModule:
    """Tells Ansible about the filter."""

    def filters(self):
        return {"lab_windows_state_diff": lab_windows_state_diff}
