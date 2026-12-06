"""Authentication, registration, and stateful refresh-token rotation services."""

from datetime import datetime, timezone
import logging
import uuid

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.rate_limit import login_rate_limiter
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.refresh_session import RefreshSession
from app.models.user import User
from app.schemas.auth import TokenResponse, UserLoginRequest, UserRegisterRequest
from app.schemas.user import UserRead
from app.services.exceptions import (
    AuthenticationError,
    ConflictError,
    ServiceDatabaseError,
)

logger = logging.getLogger(__name__)


def _as_utc(dt: datetime) -> datetime:
    """Normalize a naive or aware datetime to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _revoke_token_family(db: Session, family_id: uuid.UUID, revoked_at: datetime) -> None:
    """Revoke every active refresh session belonging to a compromised token family."""
    db.execute(
        update(RefreshSession)
        .where(
            RefreshSession.family_id == family_id,
            RefreshSession.revoked_at.is_(None),
        )
        .values(revoked_at=revoked_at)
    )


def register_user(db: Session, payload: UserRegisterRequest) -> UserRead:
    """Create a new user account with normalized email and Argon2 password hash."""
    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise ConflictError("An account with this email address already exists.")

    user = User(
        email=payload.email,
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
        is_active=True,
    )

    try:
        db.add(user)
        db.commit()
        db.refresh(user)
        return UserRead.model_validate(user)
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("An account with this email address already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to register user: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to complete registration.") from exc


def authenticate_user(
    db: Session,
    payload: UserLoginRequest,
    *,
    client_ip: str,
) -> tuple[TokenResponse, str, datetime]:
    """Authenticate credentials, enforce rate limits, and issue access + refresh tokens."""
    login_rate_limiter.check_allowed(client_ip, payload.email)

    user = db.scalar(select(User).where(User.email == payload.email))
    password_valid = verify_password(
        payload.password,
        user.password_hash if user is not None else None,
    )

    if user is None or not user.is_active or not password_valid:
        login_rate_limiter.record_failure(client_ip, payload.email)
        raise AuthenticationError("Invalid email or password.")

    login_rate_limiter.reset_key(client_ip, payload.email)

    session_id = uuid.uuid4()
    family_id = uuid.uuid4()
    refresh_token, refresh_expires_at = create_refresh_token(
        user_id=user.id,
        session_id=session_id,
        family_id=family_id,
    )
    access_token, access_expires_in = create_access_token(user.id)

    refresh_session = RefreshSession(
        id=session_id,
        user_id=user.id,
        token_hash=hash_token(refresh_token),
        family_id=family_id,
        expires_at=refresh_expires_at,
    )

    try:
        db.add(refresh_session)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to persist refresh session: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to create authentication session.") from exc

    response = TokenResponse(
        access_token=access_token,
        expires_in=access_expires_in,
        user=UserRead.model_validate(user),
    )
    return response, refresh_token, refresh_expires_at


def refresh_auth_session(
    db: Session,
    raw_refresh_token: str | None,
) -> tuple[TokenResponse, str, datetime]:
    """Validate refresh token, detect reuse, rotate token, and issue fresh access token."""
    if not raw_refresh_token:
        raise AuthenticationError("Refresh token is missing.")

    token_payload = decode_token(raw_refresh_token, expected_type="refresh")
    token_digest = hash_token(raw_refresh_token)
    session = db.scalar(
        select(RefreshSession).where(RefreshSession.token_hash == token_digest)
    )

    if session is None or session.id != token_payload.jti or session.user_id != token_payload.sub:
        raise AuthenticationError("Invalid refresh session.")

    now_utc = datetime.now(timezone.utc)

    # Reuse detection: if a rotated or revoked refresh token is replayed, revoke the entire family.
    if session.revoked_at is not None or session.replaced_by_id is not None:
        try:
            _revoke_token_family(db, session.family_id, now_utc)
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        raise AuthenticationError("Refresh token reuse detected. Session revoked.")

    if _as_utc(session.expires_at) <= now_utc:
        try:
            session.revoked_at = now_utc
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        raise AuthenticationError("Refresh session has expired.")

    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("User account is inactive or unavailable.")

    new_session_id = uuid.uuid4()
    new_refresh_token, new_expires_at = create_refresh_token(
        user_id=user.id,
        session_id=new_session_id,
        family_id=session.family_id,
    )
    new_session = RefreshSession(
        id=new_session_id,
        user_id=user.id,
        token_hash=hash_token(new_refresh_token),
        family_id=session.family_id,
        expires_at=new_expires_at,
    )

    try:
        db.add(new_session)
        db.flush()
        session.revoked_at = now_utc
        session.replaced_by_id = new_session_id
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to rotate refresh session: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to refresh authentication session.") from exc

    access_token, access_expires_in = create_access_token(user.id)
    response = TokenResponse(
        access_token=access_token,
        expires_in=access_expires_in,
        user=UserRead.model_validate(user),
    )
    return response, new_refresh_token, new_expires_at


def logout_session(db: Session, raw_refresh_token: str | None) -> None:
    """Revoke the active refresh session family on logout."""
    if not raw_refresh_token:
        return

    token_digest = hash_token(raw_refresh_token)
    session = db.scalar(
        select(RefreshSession).where(RefreshSession.token_hash == token_digest)
    )
    if session is None:
        return

    now_utc = datetime.now(timezone.utc)
    try:
        _revoke_token_family(db, session.family_id, now_utc)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to revoke session during logout: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to complete logout.") from exc
