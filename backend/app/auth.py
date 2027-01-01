# @file      auth.py
# @brief     Reads development or enterprise identity tokens.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

import hashlib
from dataclasses import dataclass
from datetime import timezone

import httpx
from fastapi import Depends, Header, HTTPException, Request
from jose import jwt
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import AccessToken, User, utcnow

TOKEN_PREFIX = "apm_"


@dataclass
class Identity:
    subject: str
    name: str
    email: str | None
    token_kind: str | None = None


_jwks_cache: dict | None = None


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def local_identity(token: str, db: Session) -> Identity:
    entry = db.query(AccessToken).filter_by(token_hash=token_digest(token)).first()
    user = db.get(User, entry.user_id) if entry else None
    # The database returns naive UTC timestamps.
    if user is None or not user.is_active or entry.expires_at.replace(tzinfo=timezone.utc) <= utcnow():
        raise HTTPException(status_code=401, detail="Invalid or expired sign-in")
    return Identity(user.identity_subject, user.display_name, user.email, entry.kind)


async def get_identity(
    request: Request,
    authorization: str | None = Header(default=None),
    x_dev_user: str | None = Header(default=None, alias="X-Dev-User"),
    db: Session = Depends(get_db),
) -> Identity:
    if authorization and authorization.startswith(f"Bearer {TOKEN_PREFIX}"):
        return local_identity(authorization.removeprefix("Bearer "), db)

    if settings.dev_auth:
        subject = x_dev_user or "dev-user"
        return Identity(subject=subject, name="Development User", email="dev@example.com")

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer access token required")

    token = authorization.split(" ", 1)[1]
    if not settings.oidc_jwks_url:
        raise HTTPException(status_code=401, detail="Sign in required")

    global _jwks_cache
    if _jwks_cache is None:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(settings.oidc_jwks_url)
            response.raise_for_status()
            _jwks_cache = response.json()

    try:
        claims = jwt.decode(
            token,
            _jwks_cache,
            algorithms=["RS256"],
            audience=settings.oidc_audience or None,
            issuer=settings.oidc_issuer or None,
        )
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc

    subject = claims.get("sub")
    if not subject:
        raise HTTPException(status_code=401, detail="Access token has no subject")

    return Identity(
        subject=subject,
        name=claims.get("name") or claims.get("preferred_username") or subject,
        email=claims.get("email"),
    )
