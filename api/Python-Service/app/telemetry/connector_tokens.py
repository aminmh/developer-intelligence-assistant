"""Tokens of outside services, kept encrypted by the API (@.archcore/installation/public-server-mode.spec.md).

A token belongs to one connector and one credential. Several projects can share a credential, so the registry's
triggers remove a Git token when the last Git source that uses it is gone (clause 12).
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from infra.app_secrets import app_key, decrypt, encrypt

GIT = "git"
MAX_TOKEN_LENGTH = 8192


class TokenStoreUnavailable(RuntimeError):
    """No app key exists to encrypt a token."""


class TokenUnreadable(RuntimeError):
    """A stored token cannot be decrypted, for example because APP_SECRETS_KEY changed (F3)."""


class ConnectorTokens:
    def __init__(self, registry: Any, connector: str):
        self._registry = registry
        self._connector = connector

    def save(self, credential_id: str, token: object) -> None:
        credential_id = _identity(credential_id)
        if not isinstance(token, str) or not token.strip() or len(token) > MAX_TOKEN_LENGTH:
            raise ValueError(f"Enter a token of up to {MAX_TOKEN_LENGTH} characters.")
        key = app_key(self._registry.root)
        if key is None:
            raise TokenStoreUnavailable("The token cannot be encrypted. Set APP_SECRETS_KEY in api/.env and restart DIA.")
        self._registry.save_connector_token(self._connector, credential_id,
                                            encrypt(key, token.strip(), self._purpose(credential_id)))

    def read(self, credential_id: str) -> str | None:
        """The token, None when none is saved; ``TokenUnreadable`` when one is saved but cannot be decrypted."""
        credential_id = _identity(credential_id)
        stored = self._registry.connector_token(self._connector, credential_id)
        if stored is None:
            return None
        key = app_key(self._registry.root)
        token = decrypt(key, stored, self._purpose(credential_id)) if key else None
        if token is None:
            raise TokenUnreadable("The saved token can no longer be read. Enter it again.")
        return token

    def remove(self, credential_id: str) -> None:
        self._registry.delete_connector_token(self._connector, _identity(credential_id))

    def _purpose(self, credential_id: str) -> str:
        return f"connector:{self._connector}:{credential_id}"


def _identity(credential_id: object) -> str:
    try:
        return str(UUID(str(credential_id)))
    except ValueError:
        raise ValueError("Invalid credential identity.") from None
