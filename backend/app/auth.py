# @file      auth.py
# @brief     Reads development or enterprise identity tokens.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

from dataclasses import dataclass

import httpx
from fastapi import Header, HTTPException, Request
from jose import jwt

from app.config import settings


@dataclass
class Identity:
    subject: str
    name: str
    email: str | None


_jwks_cache: dict | None = None


async def get_identity(
    request: Request,
    authorization: str | None = Header(default=None),
    x_dev_user: str | None = Header(default=None, alias="X-Dev-User"),
) -> Identity:
    if settings.dev_auth:
        subject = x_dev_user or "dev-user"
        return Identity(subject=subject, name="Development User", email="dev@example.com")

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer access token required")

    token = authorization.split(" ", 1)[1]
    if not settings.oidc_jwks_url:
        raise HTTPException(status_code=503, detail="OIDC JWKS URL is not configured")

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
