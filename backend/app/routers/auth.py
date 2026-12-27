"""Admin session + Google OAuth routes."""
from __future__ import annotations

import time
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import services
from ..config import get_settings
from ..db import get_db
from ..security import (
    SESSION_COOKIE,
    auth_required,
    check_password,
    create_session_token,
)
from .deps import is_authenticated, require_admin

router = APIRouter()


class LoginPayload(BaseModel):
    password: str = Field(default="", max_length=512)


def _cookie_secure(request: Request) -> bool:
    s = get_settings()
    if s.cookie_secure is not None:
        return s.cookie_secure
    return s.app_base_url.lower().startswith("https://") or request.url.scheme == "https"


@router.get("/auth/session")
def session_info(request: Request) -> dict:
    s = get_settings()
    return {
        "auth_required": auth_required(),
        "authenticated": is_authenticated(request),
        "simulation_mode": s.simulation_mode,
        "app_name": s.app_name,
        "google_configured": services.google_configured(),
    }


@router.post("/auth/login")
def login(payload: LoginPayload, request: Request, response: Response) -> dict:
    if not auth_required():
        return {"ok": True, "auth_required": False}
    if not check_password(payload.password):
        time.sleep(0.4)
        raise HTTPException(status_code=401, detail="Mot de passe incorrect.")
    token = create_session_token()
    s = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=int(s.session_ttl_hours) * 3600,
        httponly=True,
        secure=_cookie_secure(request),
        samesite="lax",
        path="/",
    )
    return {"ok": True}


@router.post("/auth/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/google/login", dependencies=[Depends(require_admin)])
def google_login(db: Session = Depends(get_db)) -> dict:
    return services.start_oauth(db)


@router.get("/auth/google/callback")
def google_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
):
    base = get_settings().app_base_url.rstrip("/")
    if error:
        qs = urlencode({"youtube": "error", "message": f"Autorisation Google refusée ({error})."})
        return RedirectResponse(f"{base}/settings?{qs}", status_code=302)
    try:
        target = services.complete_oauth(db, code, state)
    except services.ServiceError as exc:
        db.rollback()
        qs = urlencode({"youtube": "error", "message": exc.message})
        return RedirectResponse(f"{base}/settings?{qs}", status_code=302)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        qs = urlencode({"youtube": "error", "message": f"Connexion YouTube impossible: {type(exc).__name__}"})
        return RedirectResponse(f"{base}/settings?{qs}", status_code=302)
    return RedirectResponse(target, status_code=302)
