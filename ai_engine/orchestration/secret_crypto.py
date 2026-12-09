"""Authenticated encryption (AES-256-GCM) and canonical approval hashing for LangGraph workflows."""

import base64
import binascii
import hashlib
import hmac
import json
import os
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_ENVELOPE_PREFIX = "AES256GCM:v1:"
_NONCE_BYTES = 12
_KEY_BYTES = 32
_MIN_KEY_CHARS = 32
_HKDF_SALT = b"agentflow-workflow-aes256gcm-v1"
_HKDF_INFO = b"agentflow-workflow-checkpoint-secret-key"
_FINGERPRINT_HKDF_SALT = b"agentflow-credential-fingerprint-v1"
_FINGERPRINT_HKDF_INFO = b"agentflow-hmac-sha256-fingerprint-key"

_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "<workflow-encryption-key>",
    "<encryption-key>",
    "<secret>",
    "<jwt-secret>",
    "changeme",
    "replace-me",
)


class WorkflowEncryptionError(RuntimeError):
    """Base error for workflow secret encryption/decryption failures."""


class WorkflowEncryptionKeyError(WorkflowEncryptionError):
    """Raised when the workflow encryption key is missing, placeholder, or invalid."""


class WorkflowSecretIntegrityError(WorkflowEncryptionError):
    """Raised when ciphertext is corrupted, tampered, or bound to wrong workflow context."""


def derive_aes256_key(raw_key: str | None) -> bytes:
    """Validate and derive a 32-byte AES-256 key from configuration (fail-closed)."""
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise WorkflowEncryptionKeyError(
            "Workflow encryption key is not configured. Set AGENTFLOW_WORKFLOW_ENCRYPTION_KEY."
        )

    cleaned = raw_key.strip()
    lowered = cleaned.lower()
    if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
        raise WorkflowEncryptionKeyError(
            "Workflow encryption key contains an invalid placeholder value."
        )

    # Support explicit 64-char hex 256-bit key
    if len(cleaned) == 64:
        try:
            hex_bytes = bytes.fromhex(cleaned)
            if len(hex_bytes) == _KEY_BYTES:
                return hex_bytes
        except ValueError:
            pass

    # Support explicit URL-safe or standard base64 32-byte key (43 or 44 chars)
    if len(cleaned) in (43, 44):
        try:
            padded = cleaned + ("=" * ((4 - len(cleaned) % 4) % 4))
            decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
            if len(decoded) == _KEY_BYTES:
                return decoded
        except (ValueError, binascii.Error):
            pass

    # Otherwise require >= 32 chars and derive 256-bit key via HKDF-SHA256
    raw_bytes = cleaned.encode("utf-8")
    if len(raw_bytes) < _MIN_KEY_CHARS:
        raise WorkflowEncryptionKeyError(
            "Workflow encryption key must be a 32-byte base64/hex key or at least 32 characters."
        )

    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=_KEY_BYTES,
        salt=_HKDF_SALT,
        info=_HKDF_INFO,
    )
    return hkdf.derive(raw_bytes)


def encrypt_secret_bytes(
    plaintext: bytes,
    *,
    encryption_key: str | None,
    aad: str,
) -> str:
    """Encrypt arbitrary bytes with AES-256-GCM and bind to `aad`, returning a versioned envelope."""
    key = derive_aes256_key(encryption_key)
    nonce = os.urandom(_NONCE_BYTES)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext, aad.encode("utf-8"))
    packed = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{_ENVELOPE_PREFIX}{packed}"


def decrypt_secret_bytes(
    envelope: str,
    *,
    encryption_key: str | None,
    aad: str,
) -> bytes:
    """Authenticate and decrypt a versioned AES-256-GCM envelope (fail closed on tampering)."""
    if not isinstance(envelope, str) or not envelope.startswith(_ENVELOPE_PREFIX):
        raise WorkflowSecretIntegrityError(
            "Invalid or unencrypted workflow secret envelope."
        )

    key = derive_aes256_key(encryption_key)
    encoded_part = envelope[len(_ENVELOPE_PREFIX) :]
    try:
        raw = base64.urlsafe_b64decode(encoded_part.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise WorkflowSecretIntegrityError("Corrupted base64 workflow secret payload.") from exc

    # Minimum: 12-byte nonce + 16-byte GCM authentication tag
    if len(raw) < _NONCE_BYTES + 16:
        raise WorkflowSecretIntegrityError("Truncated workflow secret ciphertext.")

    nonce = raw[:_NONCE_BYTES]
    ciphertext = raw[_NONCE_BYTES:]
    aesgcm = AESGCM(key)
    try:
        return aesgcm.decrypt(nonce, ciphertext, aad.encode("utf-8"))
    except InvalidTag as exc:
        raise WorkflowSecretIntegrityError(
            "Workflow secret integrity check failed (tampered payload, wrong key, or mismatched context)."
        ) from exc


def encrypt_json_payload(
    data: Any,
    *,
    encryption_key: str | None,
    aad: str,
) -> str:
    """Serialize `data` deterministically as UTF-8 JSON and encrypt via AES-256-GCM."""
    serialized = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    return encrypt_secret_bytes(serialized, encryption_key=encryption_key, aad=aad)


def decrypt_json_payload(
    envelope: str,
    *,
    encryption_key: str | None,
    aad: str,
) -> Any:
    """Verify integrity, decrypt, and decode JSON payload."""
    plaintext = decrypt_secret_bytes(envelope, encryption_key=encryption_key, aad=aad)
    try:
        return json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkflowSecretIntegrityError("Decrypted workflow payload is not valid JSON.") from exc


def is_encrypted_envelope(value: Any) -> bool:
    """Return True if `value` carries the versioned AES-256-GCM envelope prefix."""
    return isinstance(value, str) and value.startswith(_ENVELOPE_PREFIX)


def derive_fingerprint_hmac_key(raw_key: str | None) -> bytes:
    """Derive a domain-separated 256-bit HMAC key for credential fingerprints (fail-closed)."""
    master_key = derive_aes256_key(raw_key)
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=_KEY_BYTES,
        salt=_FINGERPRINT_HKDF_SALT,
        info=_FINGERPRINT_HKDF_INFO,
    )
    return hkdf.derive(master_key)


def canonical_sha256(payload: Any) -> str:
    """Compute a deterministic SHA-256 hex digest over a JSON-serializable structure."""
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def canonical_hmac_sha256(
    payload: Any,
    *,
    key_material: str | None,
    purpose: str,
) -> str:
    """Compute a domain-separated HMAC-SHA256 hex fingerprint over canonical JSON (fail-closed)."""
    hmac_key = derive_fingerprint_hmac_key(key_material)
    encoded = json.dumps(
        {"purpose": str(purpose), "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hmac.new(hmac_key, encoded, hashlib.sha256).hexdigest()


__all__ = [
    "WorkflowEncryptionError",
    "WorkflowEncryptionKeyError",
    "WorkflowSecretIntegrityError",
    "canonical_hmac_sha256",
    "canonical_sha256",
    "decrypt_json_payload",
    "decrypt_secret_bytes",
    "derive_aes256_key",
    "derive_fingerprint_hmac_key",
    "encrypt_json_payload",
    "encrypt_secret_bytes",
    "is_encrypted_envelope",
]
