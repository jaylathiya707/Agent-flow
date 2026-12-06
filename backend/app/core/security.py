"""Cryptographic password hashing (Argon2id) and JWT token helpers."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from typing import Literal
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
import jwt
from jwt import InvalidTokenError

from app.core.config import get_settings
from app.core.exceptions import AuthConfigurationError, AuthenticationError

_password_hasher = PasswordHasher()
# Precomputed hash used for constant-time dummy verification when user email is absent.
_DUMMY_ARGON2_HASH = _password_hasher.hash("AgentFlow_Timing_Dummy_99!")


@dataclass(frozen=True)
class TokenPayload:
    """Validated claims extracted from a JWT access or refresh token."""

    sub: uuid.UUID
    token_type: Literal["access", "refresh"]
    jti: uuid.UUID
    family_id: uuid.UUID | None
    exp: datetime


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    """Verify a plaintext password against an Argon2 hash in constant time."""
    if not password_hash:
        try:
            _password_hasher.verify(_DUMMY_ARGON2_HASH, plain_password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            pass
        return False

    try:
        return bool(_password_hasher.verify(password_hash, plain_password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def hash_token(raw_token: str) -> str:
    """Return a deterministic SHA-256 hex digest for storing refresh tokens safely."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _require_secret() -> tuple[str, str, int, int]:
    """Read JWT signing settings or raise AuthConfigurationError."""
    settings = get_settings()
    try:
        secret = settings.require_jwt_secret_key()
    except ValueError as exc:
        raise AuthConfigurationError(str(exc)) from exc
    return (
        secret,
        settings.jwt_algorithm,
        settings.access_token_expire_minutes,
        settings.refresh_token_expire_days,
    )


def create_access_token(user_id: uuid.UUID) -> tuple[str, int]:
    """Create a signed short-lived JWT access token and return (token, ttl_seconds)."""
    secret, algorithm, access_minutes, _ = _require_secret()
    now = datetime.now(timezone.utc)
    expires_delta = timedelta(minutes=access_minutes)
    expires_at = now + expires_delta

    claims = {
        "sub": str(user_id),
        "type": "access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(claims, secret, algorithm=algorithm)
    return token, int(expires_delta.total_seconds())


def create_refresh_token(
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    family_id: uuid.UUID,
) -> tuple[str, datetime]:
    """Create a signed refresh JWT bound to a session ID and token family."""
    secret, algorithm, _, refresh_days = _require_secret()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=refresh_days)

    claims = {
        "sub": str(user_id),
        "type": "refresh",
        "jti": str(session_id),
        "family_id": str(family_id),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(claims, secret, algorithm=algorithm)
    return token, expires_at


def decode_token(
    token: str,
    *,
    expected_type: Literal["access", "refresh"],
) -> TokenPayload:
    """Decode and validate a JWT signature, expiry, type, jti, and subject."""
    secret, algorithm, _, _ = _require_secret()
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[algorithm],
            options={"require": ["sub", "type", "jti", "exp"]},
        )
    except InvalidTokenError as exc:
        raise AuthenticationError("Invalid or expired authentication token.") from exc

    token_type = payload.get("type")
    if token_type != expected_type:
        raise AuthenticationError("Invalid token type.")

    try:
        sub_uuid = uuid.UUID(str(payload["sub"]))
        jti_uuid = uuid.UUID(str(payload["jti"]))
        family_raw = payload.get("family_id")
        family_uuid = uuid.UUID(str(family_raw)) if family_raw is not None else None
        exp_ts = int(payload["exp"])
    except (TypeError, ValueError) as exc:
        raise AuthenticationError("Malformed authentication token claims.") from exc

    if expected_type == "refresh" and family_uuid is None:
        raise AuthenticationError("Missing refresh token family identifier.")

    return TokenPayload(
        sub=sub_uuid,
        token_type=expected_type,
        jti=jti_uuid,
        family_id=family_uuid,
        exp=datetime.fromtimestamp(exp_ts, tz=timezone.utc),
    )
