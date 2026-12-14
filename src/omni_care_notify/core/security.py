"""Cryptographic utilities: Fernet AES at-rest encryption, API keys, HMAC-SHA256 verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken


class SecretDecryptionError(ValueError):
    """Raised when an encrypted credential cannot be decrypted."""


class SecretBox:
    """Fernet (AES-128-CBC + HMAC-SHA256) credential encryption at rest."""

    def __init__(self, fernet_key: str) -> None:
        try:
            self._fernet = Fernet(fernet_key.encode("utf-8"))
        except Exception as exc:
            raise ValueError("Invalid FERNET_ENCRYPTION_KEY format.") from exc

    def encrypt(self, plaintext: str) -> str:
        """Encrypt a plaintext secret into a UTF-8 Fernet token."""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        """Decrypt a Fernet token back to plaintext."""
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise SecretDecryptionError("Failed to decrypt stored credential.") from exc

    def encrypt_optional(self, plaintext: str | None) -> str | None:
        if plaintext is None or plaintext == "":
            return None
        return self.encrypt(plaintext)

    def decrypt_optional(self, ciphertext: str | None) -> str | None:
        if ciphertext is None or ciphertext == "":
            return None
        return self.decrypt(ciphertext)


def generate_api_key(prefix: str = "ocn_live_") -> str:
    """Generate a high-entropy tenant API key."""
    return f"{prefix}{secrets.token_urlsafe(32)}"


def hash_api_key(raw_api_key: str) -> str:
    """Hash a high-entropy API key with SHA-256 for indexed constant-time lookups."""
    return hashlib.sha256(raw_api_key.encode("utf-8")).hexdigest()


def verify_api_key(raw_api_key: str, expected_hash: str) -> bool:
    """Constant-time verification of a raw API key against its SHA-256 hash."""
    computed = hash_api_key(raw_api_key)
    return hmac.compare_digest(computed, expected_hash)


def compute_meta_signature(app_secret: str, raw_body: bytes) -> str:
    """Compute Meta's `X-Hub-Signature-256` header value."""
    digest = hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def verify_meta_signature(
    app_secret: str,
    raw_body: bytes,
    signature_header: str | None,
) -> bool:
    """Strictly verify Meta's `X-Hub-Signature-256` header in constant time."""
    if not app_secret or not signature_header:
        return False
    if not signature_header.startswith("sha256="):
        return False
    expected = compute_meta_signature(app_secret, raw_body)
    return hmac.compare_digest(expected, signature_header.strip())


def create_clinician_token(tenant_id: str, appointment_id: str, secret: str) -> str:
    """Create a deterministic HMAC-SHA256 token scoped strictly to one appointment."""
    message = f"clinician:v1:{tenant_id}:{appointment_id}".encode()
    mac = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")


def verify_clinician_token(
    token: str | None,
    tenant_id: str,
    appointment_id: str,
    secret: str,
) -> bool:
    """Verify an appointment-scoped clinician token in constant time."""
    if not token:
        return False
    expected = create_clinician_token(tenant_id, appointment_id, secret)
    return hmac.compare_digest(expected, token.strip())
