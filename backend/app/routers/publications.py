"""Publications REST API (drafts, upload queue, schedule, edit, cancel, retry, files)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from .. import services, storage
from ..db import get_db
from ..models import PROCESSING, SCHEDULED, UPLOADING
from ..schemas import (
    PublicationMeta,
    PublicationPatch,
    QueueRequest,
    serialize_publication,
)
from ..timeutils import as_utc
from ..youtube_api import YouTubeError
from .deps import require_admin

router = APIRouter(prefix="/publications", dependencies=[Depends(require_admin)])


def _serialize(pub) -> dict:
    return serialize_publication(pub)


def _parse_datetime(raw: str | None, field: str = "publish_at") -> datetime | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise services.ServiceError(f"Date invalide pour {field}.", code="invalid_datetime") from exc
    return as_utc(dt)


@router.get("")
def list_publications(
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> dict:
    pubs = services.list_publications(db, status=status, q=q, limit=limit)
    return {"items": [_serialize(p) for p in pubs], "count": len(pubs)}


@router.post("", status_code=201)
def create_publication(
    title: str = Form(...),
    description: str = Form(""),
    tags: str = Form(""),
    category_id: str = Form("24"),
    language: str = Form("en"),
    privacy_status: str = Form("private"),
    publish_at: str | None = Form(None),
    client_token: str | None = Form(None),
    video: UploadFile = File(...),
    thumbnail: UploadFile | None = File(None),
    db: Session = Depends(get_db),
) -> dict:
    try:
        meta = PublicationMeta(
            title=title,
            description=description,
            tags=services.parse_tags_form(tags),
            category_id=category_id,
            language=language,
            privacy_status=privacy_status,
            publish_at=_parse_datetime(publish_at),
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        msg = str(first.get("msg") or "Champs invalides.")
        msg = msg.replace("Value error, ", "")
        raise services.ServiceError(msg, code="validation_error") from exc
    token = (client_token or "").strip() or None
    pub = services.create_publication(db, meta=meta, video=video, thumbnail=thumbnail, client_token=token)
    db.refresh(pub)
    return _serialize(pub)


@router.get("/{pub_id}")
def get_publication(pub_id: str, db: Session = Depends(get_db)) -> dict:
    return _serialize(services.get_publication(db, pub_id))


@router.patch("/{pub_id}")
def patch_publication(pub_id: str, patch: PublicationPatch, db: Session = Depends(get_db)) -> dict:
    pub = services.update_publication(db, pub_id, patch)
    return _serialize(pub)


@router.delete("/{pub_id}")
def delete_publication(pub_id: str, db: Session = Depends(get_db)) -> dict:
    services.delete_publication(db, pub_id)
    return {"ok": True}


@router.post("/{pub_id}/queue")
def queue_publication(pub_id: str, req: QueueRequest, db: Session = Depends(get_db)) -> dict:
    pub = services.queue_publication(db, pub_id, req)
    return _serialize(pub)


@router.post("/{pub_id}/cancel")
def cancel_publication(pub_id: str, db: Session = Depends(get_db)) -> dict:
    pub = services.cancel_publication(db, pub_id)
    return _serialize(pub)


@router.post("/{pub_id}/retry")
def retry_publication(pub_id: str, db: Session = Depends(get_db)) -> dict:
    pub = services.retry_publication(db, pub_id)
    return _serialize(pub)


@router.post("/{pub_id}/retry-thumbnail")
def retry_thumbnail(pub_id: str, db: Session = Depends(get_db)) -> dict:
    pub = services.retry_thumbnail(db, pub_id)
    return _serialize(pub)


@router.post("/{pub_id}/thumbnail")
def replace_thumbnail(pub_id: str, thumbnail: UploadFile = File(...), db: Session = Depends(get_db)) -> dict:
    pub = services.replace_thumbnail(db, pub_id, thumbnail)
    return _serialize(pub)


def _require_local_video(pub):
    path = storage.resolve(pub.stored_video_path) if pub.stored_video_path else None
    if path is None or not path.is_file():
        raise services.ServiceError(
            "Fichier vidéo local absent (nettoyé après envoi ou jamais importé).",
            code="video_file_missing",
            status_code=404,
        )
    return path


@router.get("/{pub_id}/video")
def get_video(pub_id: str, db: Session = Depends(get_db)):
    pub = services.get_publication(db, pub_id)
    path = _require_local_video(pub)
    return FileResponse(
        path,
        media_type=pub.video_mime or "video/mp4",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/{pub_id}/thumbnail")
def get_thumbnail(pub_id: str, db: Session = Depends(get_db)):
    pub = services.get_publication(db, pub_id)
    path = storage.resolve(pub.stored_thumbnail_path) if pub.stored_thumbnail_path else None
    if path is None or not path.is_file():
        raise services.ServiceError("Aucune miniature locale.", code="thumbnail_missing", status_code=404)
    return FileResponse(
        path,
        media_type=pub.thumbnail_mime or "image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )
