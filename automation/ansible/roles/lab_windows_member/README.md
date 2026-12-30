# lab_windows_member

Joins a lab Windows server to the lab domain, in the OU you choose, and
restarts it if the join needs that. A server that is already a member is left
alone, so the role is safe to run every time.

```yaml
- name: Join the shared Windows servers
  hosts: lab_windows_members
  roles:
    - role: lab_windows_member
      vars:
        lab_windows_member_ou: OU=Resource,OU=Domain Servers
```

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_windows_member_ou` | `OU=Resource,OU=Domain Servers` | OU for the computer account, relative to the domain |
| `lab_windows_member_admin_password` | `ansible_password` | Password of the domain Administrator, for a server that has another one of its own |
| `lab_domain` | from `lab.yml` | Domain to join |

The server must already use the lab DCs for DNS, as every lab server built
from the ISO does. The join runs as the domain Administrator, whose password
is the build Administrator password (`ansible_password`); the identity phase
makes them the same.
