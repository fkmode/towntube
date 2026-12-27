from __future__ import annotations

from fastapi import HTTPException, Request

from ..security import SESSION_COOKIE, auth_required, verify_session_token


def is_authenticated(request: Request) -> bool:
    if not auth_required():
        return True
    return verify_session_token(request.cookies.get(SESSION_COOKIE))


def require_admin(request: Request) -> None:
    if not is_authenticated(request):
        raise HTTPException(status_code=401, detail="Connexion requise.")
