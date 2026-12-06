# AgentFlow — Phase 4 Implementation Report

## Overview

Phase 4 adds production-grade authentication and strict per-user authorization across the FastAPI backend, PostgreSQL schema, and React frontend while preserving all Phase 1–3 functionality.

## Security & Backend Architecture

- **Argon2id Password Hashing**: Implemented with `argon2-cffi` in `backend/app/core/security.py`, including constant-time dummy verification for unknown emails and strict password complexity validation (`8+` chars, uppercase, lowercase, digit).
- **JWT & Stateful Refresh Rotation**:
  - Short-lived access tokens (`15` minutes default, `HS256`, `type="access"`, unique `jti`, `sub`, `exp`) signed with environment-based `AGENTFLOW_JWT_SECRET_KEY`.
  - Stateful `RefreshSession` model (`backend/app/models/refresh_session.py`, migration `0003_phase4_auth_sessions`) stores SHA-256 token hashes (`token_hash`), `family_id`, `expires_at`, `revoked_at`, and `replaced_by_id`.
  - Every `POST /api/auth/refresh` rotates the session; replaying a rotated/revoked token revokes the entire `family_id`.
- **HttpOnly Cookies & CORS**: Refresh tokens are delivered via `HttpOnly`, `SameSite=Lax` cookies (`Path=/api/auth`, configurable `Secure` flag for HTTPS).
- **Login Rate Limiting**: Sliding-window failed-login limiter (`backend/app/core/rate_limit.py`) returning `429` with `Retry-After`.
- **Ownership / BOLA Protection**: Removed temporary `workspace@agentflow.local` ownership fallback. Every Project, Task, and Dashboard query verifies `Project.owner_id == current_user.id` in the service layer.

## Frontend Changes

- **In-Memory Token + Single-Flight Refresh (`frontend/src/lib/api.ts`)**: Stores access tokens strictly in memory, includes cookies via `credentials: "include"`, deduplicates concurrent `401` refreshes, and redirects to login on expiration.
- **Auth UI & Protected Routes (`frontend/src/components/AuthView.tsx`, `frontend/src/App.tsx`)**: Added Sign In and Create Account views (with confirm-password validation), session restoration state, user profile display, and Logout flow.
