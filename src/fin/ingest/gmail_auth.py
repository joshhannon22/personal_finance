"""Gmail OAuth (installed-app flow), read-only scope only.

The refresh token is stored with `keyring` (macOS Keychain) and falls back to
secrets/gmail_token.json with 0600 permissions when no keyring backend is available.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
KEYRING_SERVICE = "fin-gmail"
KEYRING_USER = "oauth-token"


class AuthRequired(Exception):
    """Raised when there is no usable Gmail token; the user must run `fin auth gmail`."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"Gmail authorization needed ({reason}). Run `fin auth gmail`.")
        self.reason = reason


class TokenStore(Protocol):
    def load(self) -> str | None: ...

    def save(self, token_json: str) -> None: ...

    def describe(self) -> str: ...


class FileTokenStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> str | None:
        return self.path.read_text() if self.path.exists() else None

    def save(self, token_json: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(token_json)
        os.chmod(self.path, 0o600)

    def describe(self) -> str:
        return str(self.path)


class KeyringTokenStore:
    def load(self) -> str | None:
        import keyring

        value: str | None = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
        return value

    def save(self, token_json: str) -> None:
        import keyring

        keyring.set_password(KEYRING_SERVICE, KEYRING_USER, token_json)

    def describe(self) -> str:
        return f"keyring service '{KEYRING_SERVICE}'"


def keyring_usable() -> bool:
    try:
        import keyring
        from keyring.backends import fail

        return not isinstance(keyring.get_keyring(), fail.Keyring)
    except Exception:
        return False


def default_store(token_path: Path) -> TokenStore:
    """Keyring when a real backend exists, else the 0600 file fallback."""
    if keyring_usable():
        return KeyringTokenStore()
    return FileTokenStore(token_path)


def _assert_readonly(scopes: list[str] | None) -> None:
    if scopes and set(scopes) - set(SCOPES):
        raise AuthRequired(f"token has non-readonly scopes {sorted(set(scopes) - set(SCOPES))}")


FlowFactory = Callable[[str, list[str]], Any]


def _default_flow_factory(client_path: str, scopes: list[str]) -> Any:
    from google_auth_oauthlib.flow import InstalledAppFlow

    return InstalledAppFlow.from_client_secrets_file(client_path, scopes=scopes)


def run_oauth_flow(
    client_path: Path, store: TokenStore, flow_factory: FlowFactory = _default_flow_factory
) -> None:
    """One-time browser login. Stores the authorized-user JSON (incl. refresh token)."""
    if not client_path.exists():
        raise FileNotFoundError(
            f"OAuth client JSON not found at {client_path}. Create a Desktop OAuth client in "
            "Google Cloud and save it there (see SETUP_CHECKLIST.md)."
        )
    flow = flow_factory(str(client_path), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True)
    _assert_readonly(list(creds.scopes or SCOPES))
    store.save(creds.to_json())


def load_credentials(store: TokenStore) -> Any:
    """Load and refresh credentials, or raise AuthRequired with a clear reason."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    raw = store.load()
    if not raw:
        raise AuthRequired("no stored token")
    try:
        info = json.loads(raw)
        _assert_readonly(info.get("scopes"))
        creds = Credentials.from_authorized_user_info(info, SCOPES)  # type: ignore[no-untyped-call]
    except (ValueError, KeyError) as exc:
        raise AuthRequired(f"stored token is unreadable: {exc}") from exc
    if creds.valid:
        return creds
    if not creds.refresh_token:
        raise AuthRequired("token expired and has no refresh token")
    try:
        creds.refresh(Request())
    except RefreshError as exc:
        raise AuthRequired("token expired or was revoked") from exc
    store.save(creds.to_json())
    return creds
