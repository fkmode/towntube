from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import storage
from .models import Publication
from .timeutils import as_utc, iso_z

PRIVACY_VALUES = ("public", "unlisted", "private")
LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


def clean_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        if raw is None:
            continue
        tag = str(raw).strip().lstrip("#").strip()
        if not tag:
            continue
        if "," in tag:
            for piece in tag.split(","):
                piece = piece.strip().lstrip("#").strip()
                if piece:
                    out.append(piece)
            continue
        out.append(tag)
    # de-duplicate case-insensitively while keeping order
    final: list[str] = []
    for t in out:
        key = t.lower()
        if key not in seen:
            seen.add(key)
            final.append(t)
    return final


def validate_meta_fields(
    *,
    title: str,
    description: str,
    tags: list[str],
    category_id: str,
    language: str,
    privacy_status: str,
) -> tuple[str, str, list[str], str, str, str]:
    title = (title or "").strip()
    if not title:
        raise ValueError("Le titre est obligatoire.")
    if len(title) > 100:
        raise ValueError("Le titre dépasse la limite YouTube de 100 caractères.")
    if "<" in title or ">" in title:
        raise ValueError("Le titre ne peut pas contenir < ou >.")
    description = description or ""
    if len(description) > 5000:
        raise ValueError("La description dépasse la limite YouTube de 5000 caractères.")
    if "<" in description or ">" in description:
        raise ValueError("La description ne peut pas contenir < ou >.")
    cleaned = clean_tags(tags)
    if len(cleaned) > 30:
        raise ValueError("Trop de tags (30 maximum).")
    if any("<" in t or ">" in t for t in cleaned):
        raise ValueError("Les tags ne peuvent pas contenir < ou >.")
    if len(cleaned) > 0 and sum(len(t) for t in cleaned) + (len(cleaned) - 1) > 500:
        raise ValueError("Les tags dépassent la limite YouTube de 500 caractères au total.")
    category_id = str(category_id or "").strip()
    if not category_id.isdigit() or len(category_id) > 4:
        raise ValueError("Catégorie YouTube invalide.")
    language = (language or "en").strip()
    if not LANGUAGE_RE.match(language):
        raise ValueError("Code de langue invalide (ex: en, fr, en-US).")
    if privacy_status not in PRIVACY_VALUES:
        raise ValueError("Visibilité invalide (public, unlisted ou private).")
    return title, description, cleaned, category_id, language, privacy_status


class PublicationMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=100)
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    category_id: str = "24"
    language: str = "en"
    privacy_status: Literal["public", "unlisted", "private"] = "private"
    publish_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title_strip(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _validate_all(self):
        title, description, cleaned, category_id, language, privacy_status = validate_meta_fields(
            title=self.title,
            description=self.description,
            tags=self.tags,
            category_id=self.category_id,
            language=self.language,
            privacy_status=self.privacy_status,
        )
        self.title = title
        self.description = description
        self.tags = cleaned
        self.category_id = category_id
        self.language = language
        self.privacy_status = privacy_status
        if self.publish_at is not None:
            self.publish_at = as_utc(self.publish_at)
            # Scheduled publications are always private until publishAt.
            self.privacy_status = "private"
        return self


class PublicationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    category_id: str | None = None
    language: str | None = None
    privacy_status: Literal["public", "unlisted", "private"] | None = None
    publish_at: datetime | None = None


class QueueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["now", "schedule"]
    publish_at: datetime | None = None


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: str | None = None
    default_category_id: str | None = None
    default_language: str | None = None
    default_privacy: Literal["public", "unlisted", "private"] | None = None


def _progress(p: Publication) -> int:
    if p.status in ("SCHEDULED", "PUBLISHED", "PROCESSING"):
        return 100
    if p.upload_total and p.upload_total > 0 and (p.upload_offset or 0) > 0:
        return max(1, min(99, int((p.upload_offset or 0) * 100 / p.upload_total)))
    if p.status == "UPLOADING":
        return 1
    return 0


def serialize_publication(p: Publication) -> dict:
    has_local_video = storage.exists(p.stored_video_path)
    has_local_thumb = storage.exists(p.stored_thumbnail_path)
    yt_thumb = None
    if p.youtube_video_id and not str(p.youtube_video_id).startswith("sim"):
        yt_thumb = f"https://i.ytimg.com/vi/{p.youtube_video_id}/hqdefault.jpg"
    local_thumb_url = None
    if has_local_thumb:
        local_thumb_url = f"/api/publications/{p.id}/thumbnail?v={(p.thumbnail_sha256 or '')[:8]}"
    return {
        "id": p.id,
        "client_token": p.client_token,
        "is_simulation": bool(p.is_simulation),
        "source": p.source,
        "title": p.title,
        "description": p.description or "",
        "tags": list(p.tags or []),
        "category_id": p.category_id,
        "language": p.language,
        "privacy_status": p.privacy_status,
        "publish_at": iso_z(p.publish_at),
        "status": p.status,
        "upload_progress": _progress(p),
        "upload_offset": p.upload_offset or 0,
        "upload_total": p.upload_total or 0,
        "video_original_name": p.video_original_name,
        "video_size": p.video_size or 0,
        "video_mime": p.video_mime,
        "video_available": has_local_video,
        "video_url": f"/api/publications/{p.id}/video" if has_local_video else None,
        "source_cleaned": bool(p.source_cleaned_at),
        "thumbnail_available": has_local_thumb,
        "thumbnail_url": local_thumb_url,
        "thumbnail_original_name": p.thumbnail_original_name,
        "thumbnail_size": p.thumbnail_size or 0,
        "thumbnail_status": p.thumbnail_status,
        "thumbnail_error": p.thumbnail_error,
        "youtube_video_id": p.youtube_video_id,
        "youtube_url": p.youtube_url,
        "youtube_thumbnail_url": yt_thumb,
        "youtube_processing_status": p.youtube_processing_status,
        "youtube_privacy_status": p.youtube_privacy_status,
        "youtube_publish_at": iso_z(p.youtube_publish_at),
        "uploaded_at": iso_z(p.uploaded_at),
        "published_at": iso_z(p.published_at),
        "attempts": p.attempts or 0,
        "next_attempt_at": iso_z(p.next_attempt_at),
        "last_error": p.last_error,
        "error_code": p.error_code,
        "cancel_requested": bool(p.cancel_requested),
        "created_at": iso_z(p.created_at),
        "updated_at": iso_z(p.updated_at),
        "display_thumbnail": local_thumb_url or yt_thumb,
        "jobs": [
            {
                "id": j.id,
                "type": j.type,
                "status": j.status,
                "attempts": j.attempts or 0,
                "last_error": j.last_error,
                "available_at": iso_z(j.available_at),
            }
            for j in sorted(p.jobs, key=lambda j: j.created_at or p.created_at)[-8:]
        ],
    }
