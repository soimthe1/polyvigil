"""
Encryption for credentials typed in the console (node passwords, API keys, tokens).

The key comes from POLYVIGIL_SECRET_KEY (or POLYVIGIL_SECRET_KEY_FILE): any long random string; it is
stretched with SHA-256 into a Fernet key (AES-128-CBC + HMAC-SHA256). Losing or changing the key
makes stored credentials unreadable: re-enter them in the console. The plaintext never leaves
the api/engine processes and is never sent back to the browser.
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

KEY_ENV = "POLYVIGIL_SECRET_KEY"


class SecretKeyMissing(RuntimeError):
    pass


def _key_material() -> str:
    value = os.environ.get(KEY_ENV)
    if not value and os.environ.get(f"{KEY_ENV}_FILE"):
        value = Path(os.environ[f"{KEY_ENV}_FILE"]).read_text(encoding="utf-8").strip()
    if not value or len(value) < 16:
        raise SecretKeyMissing(
            f"Set {KEY_ENV} (at least 16 random characters) in .env / .env.prod to store credentials"
        )
    return value


def _fernet() -> Fernet:
    digest = hashlib.sha256(_key_material().encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def available() -> bool:
    try:
        _key_material()
        return True
    except SecretKeyMissing:
        return False


def encrypt(plaintext: str | None) -> str | None:
    if not plaintext:
        return None
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretKeyMissing(f"Stored credential cannot be decrypted: {KEY_ENV} changed since it was saved") from exc
