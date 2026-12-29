"""Encryption at rest for contact postal addresses.

A leaked database file or backup holds only ciphertext; the key lives in the
environment (POSTBOX_ADDRESS_KEY), never in the database.
"""

from __future__ import annotations

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# shortcut: a single key version, no rotation command yet; add one before ever changing the key.
_VERSION = "v1"


class AddressKeyError(ValueError):
    """POSTBOX_ADDRESS_KEY is not a base64 encoded 32-byte key."""


class AddressDecryptError(ValueError):
    """Stored address cannot be decrypted with the configured key."""


def parse_key(raw: str) -> bytes:
    try:
        key = base64.urlsafe_b64decode(raw.encode("ascii"))
    except (binascii.Error, UnicodeEncodeError, ValueError) as error:
        raise AddressKeyError("POSTBOX_ADDRESS_KEY must be base64") from error
    if len(key) != 32:
        raise AddressKeyError("POSTBOX_ADDRESS_KEY must decode to 32 bytes")
    return key


def _context(correspondent_id: int) -> bytes:
    # Binds a ciphertext to its contact, so it cannot be moved to another row.
    return f"correspondent-address:{correspondent_id}".encode()


def encrypt_address(key: bytes, correspondent_id: int, address: str) -> str:
    nonce = os.urandom(12)
    sealed = AESGCM(key).encrypt(nonce, address.encode(), _context(correspondent_id))
    return f"{_VERSION}:{base64.urlsafe_b64encode(nonce + sealed).decode()}"


def decrypt_address(key: bytes, correspondent_id: int, token: str) -> str:
    version, _, payload = token.partition(":")
    if version != _VERSION:
        raise AddressDecryptError("Unknown address format")
    try:
        data = base64.urlsafe_b64decode(payload.encode())
        return AESGCM(key).decrypt(data[:12], data[12:], _context(correspondent_id)).decode()
    except (InvalidTag, binascii.Error, ValueError) as error:
        raise AddressDecryptError("Address cannot be decrypted") from error
