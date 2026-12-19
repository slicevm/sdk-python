"""Sealing a secret value for Slice Cloud, so only the gateway can open it.

Format v1, the same as the slice CLI, the npm SDK and the console::

    eph      = a fresh X25519 key pair
    shared   = X25519(eph.private, gateway.public)            (all-zero is refused)
    key      = HKDF-SHA256(ikm=shared, salt=eph.public || gateway.public, info="slice-secret-v1"), 32 bytes
    sealed   = AES-256-GCM(key, 12-byte random nonce, value as UTF-8, aad="slice-secret-v1|<account id>|<NAME>")
    envelope = "v1.<key id>.<b64url eph.public>.<b64url nonce>.<b64url sealed and tag>"

The key id is the first 16 hex characters of SHA-256(gateway.public). Sealing needs the
``cryptography`` package (a dependency of ``slicevm``); without it, :func:`can_seal` is False and
the value is sent over HTTPS for the service to seal on receipt.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
from dataclasses import dataclass

from .errors import SliceApiError

try:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.hashes import SHA256
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    _HAVE_CRYPTOGRAPHY = True
except ImportError:  # pragma: no cover - exercised by monkeypatching can_seal in tests
    _HAVE_CRYPTOGRAPHY = False

_INFO = b"slice-secret-v1"
_B64_KEY = re.compile(r"^[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True)
class SecretsPublicKey:
    """``GET /v1/manage/secrets/public-key``."""

    key_id: str
    public_key: str
    """base64url of the gateway's 32-byte X25519 public key."""
    account_id: str


def can_seal() -> bool:
    """True when values can be sealed on this machine (``cryptography`` is installed)."""
    return _HAVE_CRYPTOGRAPHY


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def from_b64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def secret_aad(account_id: str, name: str) -> bytes:
    """The additional data a sealed value is bound to: it opens only for this account and name."""
    return f"slice-secret-v1|{account_id}|{name}".encode()


def seal_secret(key: SecretsPublicKey, name: str, value: str) -> str:
    """Seals ``value`` for the gateway key; returns the envelope the management API takes."""
    if not _HAVE_CRYPTOGRAPHY:
        raise SliceApiError("unsupported", "sealing a secret needs the cryptography package")
    if not _B64_KEY.match(key.public_key):
        raise SliceApiError("internal", "the service sent a malformed secrets public key")
    gateway = from_b64url(key.public_key)
    if hashlib.sha256(gateway).hexdigest()[:16] != key.key_id:
        raise SliceApiError("internal", "the secrets public key does not match its key id")
    eph = X25519PrivateKey.generate()
    eph_public = eph.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    try:
        shared = eph.exchange(X25519PublicKey.from_public_bytes(gateway))
    except ValueError as err:
        raise SliceApiError("internal", "the secrets public key is a low-order point") from err
    if shared == bytes(32):
        raise SliceApiError("internal", "the secrets public key is a low-order point")
    aes_key = HKDF(algorithm=SHA256(), length=32, salt=eph_public + gateway, info=_INFO).derive(shared)
    nonce = os.urandom(12)
    sealed = AESGCM(aes_key).encrypt(nonce, value.encode("utf-8"), secret_aad(key.account_id, name))
    return f"v1.{key.key_id}.{b64url(eph_public)}.{b64url(nonce)}.{b64url(sealed)}"
