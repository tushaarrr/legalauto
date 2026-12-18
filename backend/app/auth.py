"""JWT bearer auth for the API.

Two roles:
  * intake   — process intakes, screen conflicts, ask follow-ups, read stats
  * approver — everything intake can do, plus /approve (the only write)

Tokens are HS256, signed with JWT_SECRET, and must carry `sub`, `role` and `exp`.
No token or a bad one -> 401; a valid token with the wrong role -> 403.

This module verifies tokens; it does not issue them to users. For local use and
tests, mint one with:  python -m app.auth approver
"""

from __future__ import annotations

import os
import sys
import time

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import config  # noqa: F401  — loads .env

ROLES = ("intake", "approver")
_bearer = HTTPBearer(auto_error=False)


def _secret() -> str:
    secret = os.environ.get("JWT_SECRET")
    if not secret:
        # Fail closed and say why, rather than a 401 that looks like a bad token.
        raise HTTPException(status_code=500, detail="JWT_SECRET is not configured on the server.")
    if len(secret.encode()) < 32:
        # A short HS256 key can be brute-forced offline from any one token, after
        # which anyone can mint an approver token. RFC 7518 3.2 asks for 256 bits.
        raise HTTPException(status_code=500, detail="JWT_SECRET is shorter than 32 bytes.")
    return secret


def mint(sub: str, role: str, ttl_seconds: int = 3600, secret: str | None = None) -> str:
    now = int(time.time())
    return jwt.encode({"sub": sub, "role": role, "iat": now, "exp": now + ttl_seconds},
                      secret or _secret(), algorithm="HS256")


def require(*roles: str):
    """FastAPI dependency: a valid token whose role is one of `roles`."""

    def check(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
        unauthorized = {"WWW-Authenticate": "Bearer"}
        if creds is None:
            raise HTTPException(status_code=401, detail="Missing bearer token.", headers=unauthorized)
        try:
            claims = jwt.decode(creds.credentials, _secret(), algorithms=["HS256"],
                                options={"require": ["exp", "sub", "role"]})
        except jwt.ExpiredSignatureError:
            raise HTTPException(status_code=401, detail="Token expired.", headers=unauthorized)
        except jwt.InvalidTokenError:
            raise HTTPException(status_code=401, detail="Invalid token.", headers=unauthorized)
        if claims["role"] not in roles:
            raise HTTPException(status_code=403, detail=f"Role '{claims['role']}' may not do this.")
        return claims

    return check


if __name__ == "__main__":
    role = sys.argv[1] if len(sys.argv) > 1 else "approver"
    if role not in ROLES:
        sys.exit(f"role must be one of {ROLES}")
    print(mint(f"dev-{role}", role, ttl_seconds=int(sys.argv[2]) if len(sys.argv) > 2 else 3600))
