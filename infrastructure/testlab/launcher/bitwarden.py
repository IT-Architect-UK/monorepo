"""Bitwarden Secrets Manager: the lab's passwords, read with one access token.

The token is typed once per run and never saved on this computer. AAP01 gets it
over SSH and keeps it in a file only its admin user can read.
"""

import base64
import json
import os
import urllib.parse
import urllib.request

import console
from settings import SECRET_ID, Settings


class Bitwarden:
    def __init__(self, base_url: str, token: str):
        # Imported here so that commands which need no password start without it.
        from bitwarden_sdk import BitwardenClient, client_settings_from_dict

        self.base_url = base_url.rstrip("/")
        self.token = token
        self.client = BitwardenClient(client_settings_from_dict({
            "apiUrl": f"{self.base_url}/api",
            "identityUrl": f"{self.base_url}/identity",
            "userAgent": "testlab",
        }))
        try:
            self.client.auth().login_access_token(token)
        except Exception as error:  # the SDK raises nothing more specific
            raise console.Stop(f"Bitwarden refused the access token: {error}") from None

    def read(self, secret_id: str) -> str:
        try:
            return self.client.secrets().get(secret_id).data.value
        except Exception as error:
            raise console.Stop(f"Bitwarden could not read secret {secret_id}: {error}") from None

    def ids_by_name(self) -> dict[str, str]:
        """The ID of every secret the token can see, by name. Names used twice are left out."""
        found: dict[str, list[str]] = {}
        for secret in self.client.secrets().list(self._organisation()).data.data:
            found.setdefault(secret.key, []).append(str(secret.id))
        return {name: ids[0] for name, ids in found.items() if len(ids) == 1}

    def _organisation(self) -> str:
        """The organisation the token belongs to.

        Listing secrets needs its ID, and the only place a machine account can
        read it is inside the sign-in ticket Bitwarden gives in exchange for the
        token (version.client-id.client-secret:encryption-key).
        """
        _, client_id, client_secret = self.token.split(":")[0].split(".")
        form = urllib.parse.urlencode({
            "grant_type": "client_credentials", "scope": "api.secrets",
            "client_id": client_id, "client_secret": client_secret,
        }).encode()
        request = urllib.request.Request(
            f"{self.base_url}/identity/connect/token", data=form, headers={"User-Agent": "testlab"})
        with urllib.request.urlopen(request, timeout=30) as reply:
            ticket = json.load(reply)["access_token"]
        claims = ticket.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["organization"]


def sign_in(settings: Settings) -> Bitwarden:
    token = os.environ.get("BWS_ACCESS_TOKEN") or console.ask_secret(
        "Paste the Bitwarden machine account access token (not shown, not saved here)")
    bitwarden = Bitwarden(str(settings.get("lab_bws_base_url")), token)
    console.ok("signed in to Bitwarden")
    return bitwarden


def names_seen(bitwarden: Bitwarden) -> dict[str, str]:
    """ids_by_name, or nothing if Bitwarden will not list them. The IDs can still be pasted."""
    try:
        return bitwarden.ids_by_name()
    except Exception as error:
        console.warn(f"Could not list the secrets by name ({type(error).__name__}), so their IDs are needed.")
        return {}


def fill_secret_ids(settings: Settings, known: dict[str, str], only: str = "") -> None:
    """Save the ID of each secret the lab needs, or of only one, found by its name in Bitwarden."""
    for question in settings.missing():
        if not question.is_secret_id or only not in ("", question.name):
            continue
        name = question.secret_name.format_map({
            "lab_vcenter_username": settings.get("lab_vcenter_username"),
            "lab_seed_username": settings.get("lab_seed_username"),
        })
        secret_id = known.get(name)
        if secret_id:
            console.ok(f"found {name}")
        elif question.optional:
            secret_id = question.example
        while not secret_id:
            answer = console.ask(f"No single secret is called {name}. Paste the ID of the right one")
            secret_id = answer if SECRET_ID.fullmatch(answer) else None
        settings.set(question.name, secret_id, question.comment)
