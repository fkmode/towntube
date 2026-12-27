"""Settings, YouTube connection state, quota and CSV import routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.orm import Session

from .. import quota, services
from ..db import get_db
from ..schemas import SettingsPatch
from ..security import auth_required
from .deps import require_admin

router = APIRouter(dependencies=[Depends(require_admin)])


@router.get("/settings")
def get_settings_route(db: Session = Depends(get_db)) -> dict:
    return {
        "settings": services.public_settings(db),
        "channel": services.serialize_channel(services.get_channel(db)),
        "quota": quota.quota_summary(db),
        "worker_alive": services.worker_alive(db),
        "auth_required": auth_required(),
    }


@router.patch("/settings")
def patch_settings_route(patch: SettingsPatch, db: Session = Depends(get_db)) -> dict:
    settings = services.update_settings(db, patch)
    return {
        "settings": settings,
        "channel": services.serialize_channel(services.get_channel(db)),
        "quota": quota.quota_summary(db),
        "worker_alive": services.worker_alive(db),
        "auth_required": auth_required(),
    }


@router.post("/youtube/disconnect")
def disconnect_youtube(db: Session = Depends(get_db)) -> dict:
    services.disconnect_youtube(db)
    return {"ok": True}


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db)) -> dict:
    return services.dashboard(db)


@router.get("/quota")
def quota_route(db: Session = Depends(get_db)) -> dict:
    return quota.quota_summary(db)


@router.post("/import/buffer-csv")
async def import_buffer_csv(file: UploadFile = File(...), db: Session = Depends(get_db)) -> dict:
    data = await file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise services.ServiceError("Fichier CSV trop volumineux (max 5 Mo).", code="file_too_large", status_code=413)
    return services.import_csv(db, data)
