"""Streaming file storage: large uploads go to disk in chunks, never fully loaded in RAM."""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError

from .config import HUB_ROOT, get_settings

CHUNK = 1024 * 1024
VIDEO_EXT_MIME = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".m4v": "video/x-m4v",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".wmv": "video/x-ms-wmv",
    ".flv": "video/x-flv",
    ".3gp": "video/3gpp",
}
THUMB_MIMES = {"JPEG": ("image/jpeg", ".jpg"), "PNG": ("image/png", ".png")}


class StorageError(Exception):
    def __init__(self, message: str, code: str = "invalid_file", status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


@dataclass
class SavedFile:
    rel_path: str
    size: int
    mime: str
    sha256: str
    original_name: str


def root() -> Path:
    raw = Path(get_settings().storage_path)
    p = (raw if raw.is_absolute() else (HUB_ROOT / raw)).resolve()
    p.mkdir(parents=True, exist_ok=True)
    (p / "videos").mkdir(exist_ok=True)
    (p / "thumbnails").mkdir(exist_ok=True)
    (p / "tmp").mkdir(exist_ok=True)
    return p


def safe_name(name: str | None) -> str:
    base = os.path.basename((name or "fichier").replace("\\", "/"))
    return re.sub(r"[^\w.\- ()]+", "_", base)[:160] or "fichier"


def resolve(rel_path: str | None) -> Path | None:
    if not rel_path:
        return None
    base = root()
    target = (base / rel_path).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target


def exists(rel_path: str | None) -> bool:
    p = resolve(rel_path)
    return bool(p and p.is_file())


def delete(rel_path: str | None) -> None:
    p = resolve(rel_path)
    if p and p.is_file():
        try:
            p.unlink()
        except OSError:
            pass


def _copy_upload(
    upload: UploadFile,
    dest_part: Path,
    max_bytes: int,
    too_big_msg: str,
    too_big_code: str = "file_too_large",
) -> tuple[int, str]:
    if dest_part.exists():
        dest_part.unlink()
    hasher = hashlib.sha256()
    size = 0
    try:
        with open(dest_part, "wb") as out:
            while True:
                chunk = upload.file.read(CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise StorageError(too_big_msg, code=too_big_code, status_code=413)
                hasher.update(chunk)
                out.write(chunk)
    except StorageError:
        dest_part.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001
        dest_part.unlink(missing_ok=True)
        raise StorageError("Lecture du fichier impossible.", code="upload_read_error") from exc
    finally:
        try:
            upload.file.seek(0)
        except Exception:  # noqa: BLE001
            pass
    return size, hasher.hexdigest()


def save_video_upload(upload: UploadFile) -> SavedFile:
    settings = get_settings()
    original = safe_name(upload.filename)
    ext = Path(original).suffix.lower()
    if ext not in VIDEO_EXT_MIME:
        raise StorageError(
            "Format vidéo non accepté. Utilisez MP4, MOV, M4V, WebM, MKV, AVI, WMV, FLV ou 3GP.",
            code="unsupported_video_format",
        )
    tmp_dir = root() / "tmp"
    part = tmp_dir / f"video-{uuid.uuid4().hex}.part"
    size, sha = _copy_upload(
        upload,
        part,
        settings.max_video_bytes,
        f"Vidéo trop volumineuse (limite {settings.max_video_bytes // (1024 * 1024)} Mo).",
    )
    if size < 16:
        part.unlink(missing_ok=True)
        raise StorageError("Le fichier vidéo est vide ou invalide.", code="empty_video")
    final_name = f"{uuid.uuid4().hex}{ext}"
    dest = root() / "videos" / final_name
    part.replace(dest)
    return SavedFile(f"videos/{final_name}", size, VIDEO_EXT_MIME[ext], sha, original)


def validate_thumbnail_file(path: Path, max_bytes: int) -> tuple[str, str]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise StorageError("Miniature illisible.", code="invalid_thumbnail") from exc
    if size < 4:
        raise StorageError("Miniature vide ou invalide.", code="invalid_thumbnail")
    if size > max_bytes:
        raise StorageError(
            f"Miniature trop lourde (max {max_bytes // (1024 * 1024)} Mo, format JPEG/PNG).",
            code="thumbnail_too_large",
        )
    try:
        with Image.open(path) as im:
            fmt = (im.format or "").upper()
            im.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise StorageError("Image de miniature invalide (JPEG ou PNG attendu).", code="invalid_thumbnail") from exc
    if fmt not in THUMB_MIMES:
        raise StorageError("Format de miniature non accepté (JPEG ou PNG uniquement).", code="invalid_thumbnail")
    return THUMB_MIMES[fmt]


def save_thumbnail_upload(upload: UploadFile) -> SavedFile:
    settings = get_settings()
    original = safe_name(upload.filename)
    tmp_dir = root() / "tmp"
    part = tmp_dir / f"thumb-{uuid.uuid4().hex}.part"
    size, sha = _copy_upload(
        upload,
        part,
        settings.max_thumbnail_bytes + 1,
        f"Miniature trop lourde (max {settings.max_thumbnail_bytes // (1024 * 1024)} Mo, format JPEG/PNG).",
        too_big_code="thumbnail_too_large",
    )
    try:
        mime, ext = validate_thumbnail_file(part, settings.max_thumbnail_bytes)
    except StorageError:
        part.unlink(missing_ok=True)
        raise
    final_name = f"{uuid.uuid4().hex}{ext}"
    dest = root() / "thumbnails" / final_name
    part.replace(dest)
    return SavedFile(f"thumbnails/{final_name}", size, mime, sha, original)


def cleanup_orphan_parts(max_age_hours: int = 24) -> int:
    tmp_dir = root() / "tmp"
    cutoff = datetime.now(timezone.utc).timestamp() - max_age_hours * 3600
    removed = 0
    for p in tmp_dir.glob("*.part"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                removed += 1
        except OSError:
            pass
    return removed
