# lab_preflight role

Runs first in every test lab playbook and stops, with a message saying what to
fix, before anything touches vCenter.

## What it checks

1. `local.yml` has replaced the example placeholders from `lab.yml`.
2. The lab passwords can be read:
   - **Bitwarden** (the default): the `BWS_ACCESS_TOKEN` environment variable
     is set and the `lab_bws_*_id` secret IDs are in `local.yml`.
   - **Ansible Vault**: used instead when
     `inventory/testlab/group_vars/all/vault.yml` exists.
3. The vCenter password actually resolves (with `no_log`, so it is never
   printed).

See `infrastructure/testlab/docs/secrets.md` for the secrets setup.

## Variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_preflight_enabled` | `true` | Set `false` only for a syntax check or CI dry run |
| `lab_preflight_placeholder_id` | all-zero UUID | The placeholder secret ID in `local.yml.example` |
