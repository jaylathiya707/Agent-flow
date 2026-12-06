"""Authentication API routes: register, login, refresh, logout, and current user."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import (
    AuthMessageResponse,
    TokenResponse,
    UserLoginRequest,
    UserRegisterRequest,
)
from app.schemas.user import UserRead
from app.services import auth_service
from app.services.exceptions import AuthenticationError

router = APIRouter(prefix="/auth", tags=["auth"])


def _extract_client_ip(request: Request) -> str:
    """Determine client IP safely for rate-limiting."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _set_refresh_cookie(
    response: Response,
    refresh_token: str,
    expires_at: datetime,
) -> None:
    """Attach the HttpOnly refresh-token cookie with environment-aware security flags."""
    settings = get_settings()
    max_age = max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds()))
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=refresh_token,
        max_age=max_age,
        expires=max_age,
        path=settings.refresh_cookie_path,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,
    )


def _clear_refresh_cookie(response: Response) -> None:
    """Expire and remove the HttpOnly refresh-token cookie."""
    settings = get_settings()
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=settings.refresh_cookie_path,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,
    )


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
def register(
    payload: UserRegisterRequest,
    db: Session = Depends(get_db),
) -> UserRead:
    """Register a user with Argon2 password hashing and unique email validation."""
    return auth_service.register_user(db, payload)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate and issue access token + HttpOnly refresh cookie",
)
def login(
    payload: UserLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Authenticate user credentials and establish a rotating refresh session."""
    token_response, refresh_token, expires_at = auth_service.authenticate_user(
        db,
        payload,
        client_ip=_extract_client_ip(request),
    )
    _set_refresh_cookie(response, refresh_token, expires_at)
    return token_response


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Rotate refresh token cookie and issue a fresh access token",
)
def refresh(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Rotate the HttpOnly refresh token and return a new short-lived access token."""
    settings = get_settings()
    raw_refresh = request.cookies.get(settings.refresh_cookie_name)
    try:
        token_response, new_refresh_token, new_expires_at = auth_service.refresh_auth_session(
            db, raw_refresh
        )
    except AuthenticationError as exc:
        err_response = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": str(exc)},
            headers={"WWW-Authenticate": "Bearer"},
        )
        _clear_refresh_cookie(err_response)
        return err_response

    _set_refresh_cookie(response, new_refresh_token, new_expires_at)
    return token_response


@router.post(
    "/logout",
    response_model=AuthMessageResponse,
    summary="Revoke refresh session and clear refresh cookie",
)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    """Revoke the active refresh session family and clear the HttpOnly cookie."""
    settings = get_settings()
    raw_refresh = request.cookies.get(settings.refresh_cookie_name)
    auth_service.logout_session(db, raw_refresh)
    _clear_refresh_cookie(response)
    return AuthMessageResponse(detail="Logged out successfully.")


@router.get(
    "/me",
    response_model=UserRead,
    summary="Get the currently authenticated user's profile",
)
def read_current_user(
    current_user: User = Depends(get_current_user),
) -> UserRead:
    """Return safe profile details for the authenticated user."""
    return UserRead.model_validate(current_user)
