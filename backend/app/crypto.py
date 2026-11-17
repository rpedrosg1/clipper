"""Encryption for stored integration credentials (never plain text in the database).

Fernet (AES-128-CBC + HMAC-SHA256, from `cryptography`) with a key derived from SECRET_KEY.
Changing SECRET_KEY makes stored credentials unreadable: the integrations must then be reconnected.
"""

import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken


class Vault:
    def __init__(self, secret_key: str):
        digest = hashlib.sha256(b"clipper/integration-credentials/v1\0" + secret_key.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(digest))

    def encrypt(self, data: dict) -> str:
        return self._fernet.encrypt(json.dumps(data).encode()).decode()

    def decrypt(self, blob: str) -> dict:
        try:
            return json.loads(self._fernet.decrypt(blob.encode()))
        except InvalidToken as exc:
            raise ValueError("credential cannot be decrypted (SECRET_KEY changed?)") from exc
