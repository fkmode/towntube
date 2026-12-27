"""Business logic shared by API routes and the worker."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import quota, storage
from .config import DEFAULT_TIMEZONE, get_settings
from .models import (
    ALL_STATUSES,
    CANCELLED,
    DRAFT,
    FAILED,
    JOB_CANCELLED,
    JOB_PENDING,
    JOB_RUNNING,
    JOB_THUMBNAIL,
    JOB_UPLOAD,
    PROCESSING,
    PUBLISHED,
    QUEUED,
    SCHEDULED,
    THUMB_FAILED,
    THUMB_NONE,
    THUMB_PENDING,
    THUMB_SENT,
    UPLOADING,
    ApiUsage,
    AppSetting,
    Channel,
    Job,
    OAuthState,
    Publication,
    utcnow,
)
from .models import JOB_PROCESS
from .schemas import (
    PublicationMeta,
    PublicationPatch,
    QueueRequest,
    SettingsPatch,
    clean_tags,
    serialize_publication,
    validate_meta_fields,
)
from .security import decrypt_secret, encrypt_secret, encryption_configured
from .storage import StorageError
from .timeutils import as_utc, iso_z
from .youtube_api import (
    GoogleOAuth,
    YouTubeError,
    build_insert_metadata,
    format_rfc3339,
    make_youtube_client,
)

DEFAULT_SETTINGS = {
    "timezone": DEFAULT_TIMEZONE,
    "default_category_id": "24",
    "default_language": "en",
    "default_privacy": "private",
}

YOUTUBE_CATEGORIES = [
    {"id": "1", "name": "Film & Animation"},
    {"id": "2", "name": "Autos & Vehicles"},
    {"id": "10", "name": "Music"},
    {"id": "15", "name": "Pets & Animals"},
    {"id": "17", "name": "Sports"},
    {"id": "19", "name": "Travel & Events"},
    {"id": "20", "name": "Gaming"},
    {"id": "22", "name": "People & Blogs"},
    {"id": "23", "name": "Comedy"},
    {"id": "24", "name": "Entertainment"},
    {"id": "25", "name": "News & Politics"},
    {"id": "26", "name": "Howto & Style"},
    {"id": "27", "name": "Education"},
    {"id": "28", "name": "Science & Technology"},
    {"id": "43", "name": "Shows"},
]

LANGUAGES = [
    {"code": "en", "name": "English"},
    {"code": "en-US", "name": "English (US)"},
    {"code": "fr", "name": "Français"},
    {"code": "fr-FR", "name": "Français (France)"},
    {"code": "es", "name": "Español"},
    {"code": "es-419", "name": "Español (LatAm)"},
    {"code": "pt-BR", "name": "Português (Brasil)"},
    {"code": "de", "name": "Deutsch"},
    {"code": "it", "name": "Italiano"},
    {"code": "ar", "name": "العربية"},
    {"code": "hi", "name": "हिन्दी"},
    {"code": "ja", "name": "日本語"},
    {"code": "ko", "name": "한국어"},
    {"code": "zh-CN", "name": "中文 (简体)"},
    {"code": "ru", "name": "Русский"},
]

TIMEZONES = [
    "America/Port-au-Prince",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "Europe/Paris",
    "Europe/London",
    "UTC",
]


class ServiceError(Exception):
    def __init__(self, message: str, *, code: str = "error", status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


# --------------------------------------------------------------------------- settings


def get_setting(session: Session, key: str, default: str | None = None) -> str | None:
    row = session.get(AppSetting, key)
    if row is not None:
        return row.value
    return DEFAULT_SETTINGS.get(key, default)


def set_setting(session: Session, key: str, value: str) -> None:
    row = session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value
        row.updated_at = utcnow()


def get_app_settings(session: Session) -> dict:
    out = {}
    for k, d in DEFAULT_SETTINGS.items():
        out[k] = get_setting(session, k, d) or d
    return out


def public_settings(session: Session) -> dict:
    s = get_settings()
    return {
        **get_app_settings(session),
        "simulation_mode": s.simulation_mode,
        "app_base_url": s.app_base_url,
        "oauth_redirect_uri": s.google_redirect_uri,
        "google_configured": bool(s.google_client_id and s.google_client_secret),
        "encryption_key_configured": encryption_configured(),
        "oauth_scopes": s.google_oauth_scopes.split(),
        "cleanup_source_after_upload": s.cleanup_source_after_upload,
        "max_video_mb": s.max_video_bytes // (1024 * 1024),
        "max_thumbnail_mb": s.max_thumbnail_bytes // (1024 * 1024),
        "categories": YOUTUBE_CATEGORIES,
        "languages": LANGUAGES,
        "timezones": TIMEZONES,
    }


def update_settings(session: Session, patch: SettingsPatch) -> dict:
    data = patch.model_dump(exclude_unset=True)
    if "timezone" in data:
        tz = data["timezone"] or DEFAULT_TIMEZONE
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            raise ServiceError("Fuseau horaire invalide.", code="invalid_timezone")
        set_setting(session, "timezone", tz)
    if "default_category_id" in data:
        cid = str(data["default_category_id"] or "")
        if not cid.isdigit() or cid not in {c["id"] for c in YOUTUBE_CATEGORIES}:
            raise ServiceError("Catégorie par défaut invalide.", code="invalid_category")
        set_setting(session, "default_category_id", cid)
    if "default_language" in data:
        lang = data["default_language"] or "en"
        try:
            validate_meta_fields(
                title="x", description="", tags=[], category_id="24", language=lang, privacy_status="private"
            )
        except ValueError as exc:
            raise ServiceError(str(exc), code="invalid_language") from exc
        set_setting(session, "default_language", lang)
    if "default_privacy" in data and data["default_privacy"]:
        set_setting(session, "default_privacy", data["default_privacy"])
    session.commit()
    return public_settings(session)


# --------------------------------------------------------------------------- channel / OAuth


def get_channel(session: Session) -> Channel | None:
    return session.execute(select(Channel).order_by(Channel.updated_at.desc())).scalars().first()


def serialize_channel(ch: Channel | None) -> dict | None:
    if ch is None:
        return None
    return {
        "channel_id": ch.channel_id,
        "title": ch.title,
        "thumbnail_url": ch.thumbnail_url,
        "status": ch.status,
        "connected_at": iso_z(ch.connected_at),
        "token_expires_at": iso_z(ch.token_expires_at),
        "scopes": ch.scopes.split() if ch.scopes else [],
        "last_error": ch.last_error,
        "is_simulation": bool(ch.is_simulation),
    }


def _ensure_simulated_channel(session: Session) -> Channel:
    ch = get_channel(session)
    if ch is not None and ch.is_simulation and ch.status == "connected":
        return ch
    session.execute(delete(Channel))
    ch = Channel(
        channel_id="UC_SIMULATION_DEMO",
        title="Chaîne de démonstration (simulation)",
        thumbnail_url=None,
        access_token_enc=encrypt_secret("sim-access"),
        refresh_token_enc=encrypt_secret("sim-refresh"),
        token_expires_at=utcnow() + timedelta(days=365),
        scopes=get_settings().google_oauth_scopes,
        status="connected",
        is_simulation=True,
    )
    session.add(ch)
    session.commit()
    session.refresh(ch)
    return ch


def google_configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret and s.google_redirect_uri)


def start_oauth(session: Session) -> dict:
    s = get_settings()
    if s.simulation_mode:
        _ensure_simulated_channel(session)
        return {"authorize_url": f"{s.app_base_url.rstrip('/')}/settings?youtube=connected&simulation=1", "simulation": True}
    if not google_configured():
        raise ServiceError(
            "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET manquants dans le fichier .env du serveur.",
            code="google_not_configured",
            status_code=503,
        )
    if not encryption_configured():
        raise ServiceError(
            "TOKEN_ENCRYPTION_KEY manquant dans le fichier .env du serveur.",
            code="encryption_not_configured",
            status_code=503,
        )
    state = secrets.token_urlsafe(32)
    now = utcnow()
    # purge old states
    session.execute(delete(OAuthState).where(OAuthState.expires_at < now - timedelta(hours=1)))
    session.add(OAuthState(state=state, created_at=now, expires_at=now + timedelta(minutes=10)))
    session.commit()
    with GoogleOAuth() as oauth:
        url = oauth.authorize_url(
            state,
            client_id=s.google_client_id,
            redirect_uri=s.google_redirect_uri,
            scopes=s.google_oauth_scopes,
        )
    return {"authorize_url": url, "simulation": False}


def validate_oauth_state(session: Session, state: str | None) -> OAuthState:
    if not state:
        raise ServiceError("Paramètre state OAuth manquant.", code="invalid_state", status_code=400)
    row = session.get(OAuthState, state)
    now = utcnow()
    if row is None or row.consumed:
        raise ServiceError("État OAuth inconnu ou déjà utilisé.", code="invalid_state", status_code=400)
    if as_utc(row.expires_at) < now:
        row.consumed = True
        session.commit()
        raise ServiceError("État OAuth expiré. Recommencez la connexion.", code="invalid_state", status_code=400)
    row.consumed = True
    session.commit()
    return row


def complete_oauth(session: Session, code: str | None, state: str | None) -> str:
    s = get_settings()
    validate_oauth_state(session, state)
    if not code:
        raise ServiceError("Code d'autorisation Google manquant.", code="missing_code")
    if not google_configured():
        raise ServiceError("Configuration Google incomplète.", code="google_not_configured", status_code=503)
    try:
        with GoogleOAuth() as oauth:
            tokens = oauth.exchange_code(
                code,
                client_id=s.google_client_id,
                client_secret=s.google_client_secret,
                redirect_uri=s.google_redirect_uri,
            )
            access_token = tokens.get("access_token")
            refresh_token = tokens.get("refresh_token")
            expires_in = int(tokens.get("expires_in") or 3600)
            if not access_token:
                raise ServiceError("Google n'a pas renvoyé de jeton d'accès.", code="oauth_failed")
            if not refresh_token:
                raise ServiceError(
                    "Google n'a pas renvoyé de refresh token. Révoquez l'accès dans votre compte Google "
                    "puis reconnectez-vous (prompt=consent).",
                    code="missing_refresh_token",
                )
            client = make_youtube_client()
            channel = client.channels_mine(access_token)
    except YouTubeError as exc:
        raise ServiceError(exc.message, code=exc.code, status_code=502) from exc
    quota.log_usage(session, "channels.list", 1, http_status=200)
    snippet = channel.get("snippet") or {}
    thumbs = snippet.get("thumbnails") or {}
    thumb_url = None
    for k in ("high", "medium", "default"):
        if thumbs.get(k, {}).get("url"):
            thumb_url = thumbs[k]["url"]
            break
    session.execute(delete(Channel))
    ch = Channel(
        channel_id=channel["id"],
        title=snippet.get("title") or "",
        thumbnail_url=thumb_url,
        access_token_enc=encrypt_secret(access_token),
        refresh_token_enc=encrypt_secret(refresh_token),
        token_expires_at=utcnow() + timedelta(seconds=expires_in),
        scopes=tokens.get("scope") or s.google_oauth_scopes,
        status="connected",
        is_simulation=False,
    )
    session.add(ch)
    session.commit()
    return f"{s.app_base_url.rstrip('/')}/settings?youtube=connected"


def disconnect_youtube(session: Session) -> None:
    ch = get_channel(session)
    if ch is not None:
        if not ch.is_simulation:
            try:
                refresh = decrypt_secret(ch.refresh_token_enc)
                with GoogleOAuth() as oauth:
                    oauth.revoke(refresh)
            except Exception:  # noqa: BLE001 - local disconnect still succeeds
                pass
        session.delete(ch)
        session.commit()


def get_access_token(session: Session, channel: Channel, *, force_refresh: bool = False) -> str:
    if channel.is_simulation:
        return "sim-access-token"
    now = utcnow()
    expires = as_utc(channel.token_expires_at)
    if not force_refresh and expires and expires > now + timedelta(seconds=60):
        try:
            return decrypt_secret(channel.access_token_enc)
        except RuntimeError:
            pass
    s = get_settings()
    if not google_configured():
        raise YouTubeError("Configuration Google incomplète.", code="google_not_configured", requires_reauth=True)
    try:
        refresh = decrypt_secret(channel.refresh_token_enc)
    except RuntimeError as exc:
        channel.status = "reauth_required"
        channel.last_error = str(exc)
        session.commit()
        raise YouTubeError(str(exc), code="reauth_required", requires_reauth=True) from exc
    try:
        with GoogleOAuth() as oauth:
            data = oauth.refresh(refresh, client_id=s.google_client_id, client_secret=s.google_client_secret)
    except YouTubeError as exc:
        if exc.requires_reauth:
            channel.status = "reauth_required"
            channel.last_error = exc.message
            channel.updated_at = utcnow()
            session.commit()
        raise
    access = data.get("access_token")
    if not access:
        raise YouTubeError("Réponse de rafraîchissement Google invalide.", code="oauth_failed")
    channel.access_token_enc = encrypt_secret(access)
    if data.get("refresh_token"):
        channel.refresh_token_enc = encrypt_secret(data["refresh_token"])
    channel.token_expires_at = now + timedelta(seconds=int(data.get("expires_in") or 3600))
    channel.status = "connected"
    channel.last_error = None
    channel.updated_at = now
    session.commit()
    return access


def require_channel(session: Session) -> Channel:
    ch = get_channel(session)
    if ch is None:
        raise ServiceError("Aucune chaîne YouTube connectée. Allez dans Paramètres > Connexion YouTube.", code="not_connected", status_code=409)
    if ch.status != "connected":
        raise ServiceError(
            "Autorisation YouTube expirée ou révoquée. Reconnectez votre chaîne dans Paramètres.",
            code="reauth_required",
            status_code=409,
        )
    return ch


# --------------------------------------------------------------------------- publications


def parse_tags_form(raw: str | None) -> list[str]:
    if not raw:
        return []
    raw = raw.strip()
    if raw.startswith("["):
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return clean_tags([str(x) for x in data])
        except json.JSONDecodeError:
            pass
    return clean_tags([part for part in raw.replace("\n", ",").split(",")])


def get_publication(session: Session, pub_id: str) -> Publication:
    pub = session.get(Publication, pub_id)
    if pub is None:
        raise ServiceError("Publication introuvable.", code="not_found", status_code=404)
    return pub


def create_publication(
    session: Session,
    *,
    meta: PublicationMeta,
    video: UploadFile | None,
    thumbnail: UploadFile | None,
    client_token: str | None = None,
) -> Publication:
    if client_token:
        existing = session.execute(select(Publication).where(Publication.client_token == client_token)).scalars().first()
        if existing:
            return existing
    if video is None or not video.filename:
        raise ServiceError("Sélectionnez un fichier vidéo.", code="missing_video")
    if not encryption_configured():
        raise ServiceError(
            "TOKEN_ENCRYPTION_KEY manquant dans .env (générez-le avec: python -m app.cli keygen).",
            code="encryption_not_configured",
            status_code=503,
        )
    try:
        saved_video = storage.save_video_upload(video)
    except StorageError as exc:
        raise ServiceError(exc.message, code=exc.code, status_code=exc.status_code) from exc
    saved_thumb = None
    if thumbnail is not None and thumbnail.filename:
        try:
            saved_thumb = storage.save_thumbnail_upload(thumbnail)
        except StorageError as exc:
            storage.delete(saved_video.rel_path)
            raise ServiceError(exc.message, code=exc.code, status_code=exc.status_code) from exc
    settings = get_settings()
    pub = Publication(
        client_token=client_token,
        is_simulation=settings.simulation_mode,
        source="upload",
        title=meta.title,
        description=meta.description,
        tags=meta.tags,
        category_id=meta.category_id,
        language=meta.language,
        privacy_status=meta.privacy_status,
        publish_at=meta.publish_at,
        stored_video_path=saved_video.rel_path,
        video_original_name=saved_video.original_name,
        video_size=saved_video.size,
        video_mime=saved_video.mime,
        video_sha256=saved_video.sha256,
        status=DRAFT,
        upload_total=saved_video.size,
    )
    if saved_thumb:
        pub.stored_thumbnail_path = saved_thumb.rel_path
        pub.thumbnail_original_name = saved_thumb.original_name
        pub.thumbnail_mime = saved_thumb.mime
        pub.thumbnail_size = saved_thumb.size
        pub.thumbnail_sha256 = saved_thumb.sha256
        pub.thumbnail_status = THUMB_PENDING
    else:
        pub.thumbnail_status = THUMB_NONE
    session.add(pub)
    session.commit()
    session.refresh(pub)
    return pub


def enqueue_job(session: Session, pub_id: str, job_type: str, *, delay_seconds: float = 0, max_attempts: int = 5) -> Job:
    existing = session.execute(
        select(Job).where(
            Job.publication_id == pub_id,
            Job.type == job_type,
            Job.status.in_((JOB_PENDING, JOB_RUNNING)),
        )
    ).scalars().first()
    now = utcnow()
    available = now + timedelta(seconds=max(0.0, delay_seconds))
    if existing:
        if existing.status == JOB_PENDING and available < as_utc(existing.available_at):
            existing.available_at = available
        return existing
    job = Job(
        publication_id=pub_id,
        type=job_type,
        status=JOB_PENDING,
        attempts=0,
        max_attempts=max_attempts,
        available_at=available,
    )
    session.add(job)
    return job


def queue_publication(session: Session, pub_id: str, req: QueueRequest) -> Publication:
    pub = get_publication(session, pub_id)
    if pub.status != DRAFT:
        raise ServiceError("Seul un brouillon peut être lancé.", code="invalid_status", status_code=409)
    require_channel(session)
    if not pub.stored_video_path or not storage.exists(pub.stored_video_path):
        raise ServiceError("Le fichier vidéo local est introuvable. Recréez la publication.", code="missing_video_file", status_code=409)
    now = utcnow()
    if req.mode == "schedule":
        if req.publish_at is None:
            raise ServiceError("Choisissez une date et une heure de publication.", code="missing_schedule")
        when = as_utc(req.publish_at)
        assert when is not None
        if when <= now + timedelta(seconds=30):
            raise ServiceError("La date programmée doit être dans le futur (au moins 1 minute).", code="invalid_schedule")
        pub.publish_at = when
        # Règle officielle YouTube : programmation = privacyStatus private + publishAt.
        pub.privacy_status = "private"
    else:
        pub.publish_at = None
        # La visibilité choisie explicitement dans le brouillon est conservée.
    pub.status = QUEUED
    pub.last_error = None
    pub.error_code = None
    pub.attempts = 0
    pub.cancel_requested = False
    pub.next_attempt_at = None
    pub.upload_offset = 0
    pub.upload_total = pub.video_size
    pub.upload_session_uri = None
    pub.updated_at = now
    enqueue_job(session, pub.id, JOB_UPLOAD, delay_seconds=0)
    session.commit()
    session.refresh(pub)
    return pub


def _validate_future_schedule(dt: datetime) -> datetime:
    dt = as_utc(dt)  # type: ignore[assignment]
    assert dt is not None
    if dt <= utcnow() + timedelta(seconds=30):
        raise ServiceError("La date programmée doit être dans le futur (au moins 1 minute).", code="invalid_schedule")
    return dt


def _writable_snippet(current: dict) -> dict:
    keep = ("title", "description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage")
    return {k: current[k] for k in keep if k in current and current[k] is not None}


def _writable_status(current: dict) -> dict:
    keep = (
        "privacyStatus",
        "publishAt",
        "embeddable",
        "license",
        "publicStatsViewable",
        "selfDeclaredMadeForKids",
        "containsSyntheticMedia",
    )
    return {k: current[k] for k in keep if k in current and current[k] is not None}


def _merge_video_update(pub: Publication, values: dict, current_video: dict) -> dict:
    snippet = _writable_snippet(current_video.get("snippet") or {})
    snippet.update(
        {
            "title": values["title"],
            "description": values["description"],
            "tags": values["tags"],
            "categoryId": values["category_id"],
        }
    )
    if values.get("language"):
        snippet["defaultLanguage"] = values["language"]
    status = _writable_status(current_video.get("status") or {})
    new_publish_at = values.get("publish_at")
    if new_publish_at is not None:
        status["privacyStatus"] = "private"
        status["publishAt"] = format_rfc3339(new_publish_at)
    else:
        status.pop("publishAt", None)
        status["privacyStatus"] = values["privacy_status"]
    status.setdefault("selfDeclaredMadeForKids", False)
    return {"id": pub.youtube_video_id, "snippet": snippet, "status": status}


def _call_with_reauth(session: Session, channel: Channel, fn):
    """Run fn(access_token) and refresh the OAuth token once on 401."""
    token = get_access_token(session, channel)
    try:
        return fn(token)
    except YouTubeError as exc:
        if exc.http_status == 401:
            token = get_access_token(session, channel, force_refresh=True)
            return fn(token)
        raise


def update_publication(session: Session, pub_id: str, patch: PublicationPatch) -> Publication:
    pub = get_publication(session, pub_id)
    data = patch.model_dump(exclude_unset=True)
    if not data:
        return pub
    if pub.status in (UPLOADING, PROCESSING):
        raise ServiceError(
            "Modification impossible pendant l'upload ou le traitement. Réessayez quand le statut est stable.",
            code="busy",
            status_code=409,
        )
    if pub.status == CANCELLED:
        raise ServiceError("Publication annulée : modification impossible.", code="invalid_status", status_code=409)
    if pub.status == FAILED and pub.youtube_video_id:
        raise ServiceError(
            "Vidéo en échec : réessayez la publication avant de modifier les informations.",
            code="invalid_status",
            status_code=409,
        )

    now = utcnow()
    new_title = data.get("title", pub.title)
    new_desc = data.get("description", pub.description)
    new_tags = data.get("tags", list(pub.tags or []))
    new_cat = data.get("category_id", pub.category_id)
    new_lang = data.get("language", pub.language)
    new_privacy = data.get("privacy_status", pub.privacy_status)
    publish_at_given = "publish_at" in data
    new_publish_at = as_utc(data.get("publish_at")) if publish_at_given else as_utc(pub.publish_at)

    # Scheduling/visibility rules
    if pub.status in (DRAFT, QUEUED):
        if publish_at_given:
            if new_publish_at is not None:
                new_publish_at = _validate_future_schedule(new_publish_at)
                new_privacy = "private"
            else:
                new_privacy = data.get("privacy_status", pub.privacy_status)
        elif pub.publish_at is not None:
            # keep scheduled draft private
            new_privacy = "private"
    elif pub.status == SCHEDULED:
        if publish_at_given and new_publish_at is None:
            raise ServiceError(
                "Pour annuler une programmation, utilisez le bouton Annuler (cela retire publishAt sur YouTube).",
                code="invalid_schedule",
            )
        if publish_at_given:
            new_publish_at = _validate_future_schedule(new_publish_at)  # type: ignore[arg-type]
        new_privacy = "private"
    elif pub.status == PUBLISHED:
        if publish_at_given and new_publish_at is not None:
            raise ServiceError(
                "Impossible de programmer une vidéo déjà publiée. Seule la visibilité peut être modifiée.",
                code="invalid_schedule",
                status_code=409,
            )
        new_publish_at = None
    elif pub.status == FAILED:
        new_publish_at = as_utc(pub.publish_at)

    try:
        title, description, tags, category_id, language, privacy = validate_meta_fields(
            title=new_title,
            description=new_desc,
            tags=new_tags,
            category_id=new_cat,
            language=new_lang,
            privacy_status=new_privacy,
        )
    except ValueError as exc:
        raise ServiceError(str(exc), code="validation_error") from exc

    values = {
        "title": title,
        "description": description,
        "tags": tags,
        "category_id": category_id,
        "language": language,
        "privacy_status": privacy,
        "publish_at": new_publish_at,
    }

    if pub.youtube_video_id and pub.status in (SCHEDULED, PUBLISHED):
        channel = require_channel(session)
        client = make_youtube_client()
        current = None
        try:
            current = _call_with_reauth(session, channel, lambda tok: client.get_video(tok, pub.youtube_video_id, parts="snippet,status"))
            quota.log_usage(session, "videos.list", 1, publication_id=pub.id, http_status=200)
            if current is None:
                raise ServiceError("Vidéo introuvable sur YouTube (elle a peut-être été supprimée).", code="not_found", status_code=404)
            cur_privacy = (current.get("status") or {}).get("privacyStatus")
            if pub.status == SCHEDULED and cur_privacy in ("public", "unlisted"):
                # YouTube already published it (status sync not yet run): treat as published.
                pub.status = PUBLISHED
                pub.published_at = as_utc(pub.publish_at) or now
                pub.privacy_status = cur_privacy
            if pub.status == PUBLISHED:
                if "privacy_status" not in data and cur_privacy in ("public", "unlisted", "private"):
                    privacy = cur_privacy
                    values["privacy_status"] = cur_privacy
                if publish_at_given and as_utc(data.get("publish_at")) is not None:
                    raise ServiceError(
                        "Impossible de programmer une vidéo déjà publiée. Seule la visibilité peut être modifiée.",
                        code="invalid_schedule",
                        status_code=409,
                    )
                values["publish_at"] = None
                new_publish_at = None
            body = _merge_video_update(pub, values, current)
            _call_with_reauth(session, channel, lambda tok: client.update_video(tok, body, "snippet,status"))
            quota.log_usage(session, "videos.update", 50, publication_id=pub.id, http_status=200)
        except YouTubeError as exc:
            quota.log_usage(
                session,
                "videos.update" if current is not None else "videos.list",
                0,
                publication_id=pub.id,
                http_status=exc.http_status,
                quota_error=exc.quota_exceeded,
                detail=exc.message,
            )
            if exc.requires_reauth:
                channel.status = "reauth_required"
                channel.last_error = exc.message
            session.commit()
            raise ServiceError(exc.message, code=exc.code, status_code=409 if exc.requires_reauth else 502) from exc
        pub.youtube_publish_at = values["publish_at"]
        pub.youtube_privacy_status = values["privacy_status"]
        if values["publish_at"] is None and pub.status == PUBLISHED and "published_at" not in data:
            pub.published_at = pub.published_at or now

    pub.title = values["title"]
    pub.description = values["description"]
    pub.tags = values["tags"]
    pub.category_id = values["category_id"]
    pub.language = values["language"]
    pub.privacy_status = values["privacy_status"]
    pub.publish_at = values["publish_at"]
    pub.updated_at = now
    session.commit()
    session.refresh(pub)
    return pub


def _youtube_cancel_schedule(session: Session, channel: Channel, pub: Publication, *, target_status: str) -> None:
    """Cancel scheduling: YouTube requires private + publishAt removed via videos.update."""
    client = make_youtube_client()
    try:
        current = _call_with_reauth(session, channel, lambda tok: client.get_video(tok, pub.youtube_video_id, parts="snippet,status"))
        quota.log_usage(session, "videos.list", 1, publication_id=pub.id, http_status=200)
        if current is None:
            raise ServiceError("Vidéo introuvable sur YouTube.", code="not_found", status_code=404)
        snippet = _writable_snippet(current.get("snippet") or {})
        # videos.update requires title and categoryId when snippet is included.
        snippet.setdefault("title", pub.title)
        snippet.setdefault("categoryId", pub.category_id)
        status = _writable_status(current.get("status") or {})
        status["privacyStatus"] = "private"
        status.pop("publishAt", None)
        status.setdefault("selfDeclaredMadeForKids", False)
        body = {"id": pub.youtube_video_id, "snippet": snippet, "status": status}
        result = _call_with_reauth(session, channel, lambda tok: client.update_video(tok, body, "snippet,status"))
        quota.log_usage(session, "videos.update", 50, publication_id=pub.id, http_status=200)
        if (result.get("status") or {}).get("publishAt"):
            raise ServiceError(
                "YouTube a conservé une date de publication programmée. Vérifiez dans YouTube Studio.",
                code="cancel_not_confirmed",
                status_code=502,
            )
    except YouTubeError as exc:
        quota.log_usage(
            session,
            "videos.update",
            0,
            publication_id=pub.id,
            http_status=exc.http_status,
            quota_error=exc.quota_exceeded,
            detail=exc.message,
        )
        if exc.requires_reauth:
            channel.status = "reauth_required"
            channel.last_error = exc.message
            session.commit()
        raise ServiceError(exc.message, code=exc.code, status_code=409 if exc.requires_reauth else 502) from exc
    pub.status = target_status
    pub.youtube_publish_at = None
    pub.youtube_privacy_status = "private"
    pub.cancel_requested = True
    pub.updated_at = utcnow()
    for job in pub.jobs:
        if job.status in (JOB_PENDING, JOB_RUNNING):
            job.status = JOB_CANCELLED
            job.updated_at = utcnow()


def cancel_publication(session: Session, pub_id: str) -> Publication:
    pub = get_publication(session, pub_id)
    now = utcnow()
    if pub.status == PUBLISHED:
        raise ServiceError(
            "Impossible d'annuler une vidéo déjà publiée (la retirer manuellement dans YouTube Studio si besoin).",
            code="already_published",
            status_code=409,
        )
    if pub.status in (DRAFT, QUEUED, FAILED):
        for job in pub.jobs:
            if job.status in (JOB_PENDING, JOB_RUNNING):
                job.status = JOB_CANCELLED
                job.updated_at = now
        pub.status = CANCELLED
        pub.cancel_requested = True
        pub.updated_at = now
        session.commit()
        session.refresh(pub)
        return pub
    if pub.status == UPLOADING:
        pub.cancel_requested = True
        pub.updated_at = now
        session.commit()
        session.refresh(pub)
        return pub
    if pub.status == PROCESSING:
        if pub.youtube_video_id:
            channel = require_channel(session)
            _youtube_cancel_schedule(session, channel, pub, target_status=CANCELLED)
        else:
            pub.status = CANCELLED
            pub.cancel_requested = True
        session.commit()
        session.refresh(pub)
        return pub
    if pub.status == SCHEDULED:
        if not pub.youtube_video_id:
            pub.status = CANCELLED
            pub.cancel_requested = True
            pub.updated_at = now
            session.commit()
            session.refresh(pub)
            return pub
        channel = require_channel(session)
        _youtube_cancel_schedule(session, channel, pub, target_status=CANCELLED)
        session.commit()
        session.refresh(pub)
        return pub
    raise ServiceError("Annulation impossible dans ce statut.", code="invalid_status", status_code=409)


def retry_publication(session: Session, pub_id: str) -> Publication:
    pub = get_publication(session, pub_id)
    if pub.status != FAILED:
        raise ServiceError("Seule une publication en échec peut être relancée.", code="invalid_status", status_code=409)
    pub.last_error = None
    pub.error_code = None
    pub.cancel_requested = False
    pub.attempts = 0
    pub.next_attempt_at = None
    pub.updated_at = utcnow()
    if pub.youtube_video_id:
        # Never upload a second video: resume from the existing YouTube video only.
        pub.status = PROCESSING
        enqueue_job(session, pub.id, JOB_PROCESS, delay_seconds=0, max_attempts=40)
    else:
        # Resume the existing resumable session if any (no duplicate upload).
        pub.status = QUEUED
        if not pub.upload_total:
            pub.upload_total = pub.video_size
        enqueue_job(session, pub.id, JOB_UPLOAD, delay_seconds=0)
    session.commit()
    session.refresh(pub)
    return pub


def retry_thumbnail(session: Session, pub_id: str) -> Publication:
    pub = get_publication(session, pub_id)
    if not pub.youtube_video_id:
        raise ServiceError("La vidéo n'est pas encore envoyée sur YouTube.", code="not_uploaded", status_code=409)
    if pub.youtube_processing_status != "succeeded":
        raise ServiceError("Attendez la fin du traitement YouTube avant d'envoyer la miniature.", code="not_processed", status_code=409)
    if not storage.exists(pub.stored_thumbnail_path):
        raise ServiceError("Aucune miniature locale : ajoutez une image d'abord.", code="missing_thumbnail", status_code=409)
    pub.thumbnail_status = THUMB_PENDING
    pub.thumbnail_error = None
    pub.updated_at = utcnow()
    enqueue_job(session, pub.id, JOB_THUMBNAIL, delay_seconds=0, max_attempts=3)
    session.commit()
    session.refresh(pub)
    return pub


def replace_thumbnail(session: Session, pub_id: str, thumbnail: UploadFile) -> Publication:
    pub = get_publication(session, pub_id)
    if pub.status in (UPLOADING, PROCESSING):
        raise ServiceError("Modification de miniature impossible pendant l'upload/traitement.", code="busy", status_code=409)
    if pub.status == CANCELLED:
        raise ServiceError("Publication annulée.", code="invalid_status", status_code=409)
    try:
        saved = storage.save_thumbnail_upload(thumbnail)
    except StorageError as exc:
        raise ServiceError(exc.message, code=exc.code, status_code=exc.status_code) from exc
    old = pub.stored_thumbnail_path
    pub.stored_thumbnail_path = saved.rel_path
    pub.thumbnail_original_name = saved.original_name
    pub.thumbnail_mime = saved.mime
    pub.thumbnail_size = saved.size
    pub.thumbnail_sha256 = saved.sha256
    pub.thumbnail_status = THUMB_PENDING
    pub.thumbnail_error = None
    pub.updated_at = utcnow()
    if old and old != saved.rel_path:
        storage.delete(old)
    if pub.youtube_video_id and pub.youtube_processing_status == "succeeded" and pub.status in (SCHEDULED, PUBLISHED):
        enqueue_job(session, pub.id, JOB_THUMBNAIL, delay_seconds=0, max_attempts=3)
    session.commit()
    session.refresh(pub)
    return pub


def delete_publication(session: Session, pub_id: str) -> None:
    pub = get_publication(session, pub_id)
    if pub.youtube_video_id:
        raise ServiceError(
            "Cette vidéo existe sur YouTube : suppression locale refusée pour ne jamais toucher à vos vidéos YouTube.",
            code="has_youtube_video",
            status_code=409,
        )
    if pub.status not in (DRAFT, CANCELLED, FAILED):
        raise ServiceError("Seuls les brouillons, annulations ou échecs locaux peuvent être supprimés.", code="invalid_status", status_code=409)
    if pub.stored_video_path:
        storage.delete(pub.stored_video_path)
    if pub.stored_thumbnail_path:
        storage.delete(pub.stored_thumbnail_path)
    session.delete(pub)
    session.commit()


def list_publications(session: Session, *, status: str | None = None, q: str | None = None, limit: int = 200) -> list[Publication]:
    stmt = select(Publication).order_by(Publication.created_at.desc()).limit(limit)
    if status:
        statuses = [s.strip().upper() for s in status.split(",") if s.strip()]
        if statuses:
            stmt = stmt.where(Publication.status.in_(statuses))
    if q:
        stmt = stmt.where(Publication.title.ilike(f"%{q}%"))
    return list(session.execute(stmt).scalars().all())


def dashboard(session: Session) -> dict:
    rows = session.execute(select(Publication.status, func.count(Publication.id)).group_by(Publication.status)).all()
    counts = {s: 0 for s in ALL_STATUSES}
    for st, n in rows:
        counts[st] = int(n)
    counts["active"] = counts[UPLOADING] + counts[PROCESSING]
    counts["in_progress"] = counts[QUEUED] + counts[UPLOADING] + counts[PROCESSING]
    recent = list(session.execute(select(Publication).order_by(Publication.created_at.desc()).limit(8)).scalars().all())
    return {
        "counts": counts,
        "recent": [serialize_publication(p) for p in recent],
        "quota": quota.quota_summary(session),
        "channel": serialize_channel(get_channel(session)),
        "worker_alive": worker_alive(session),
    }


def worker_alive(session: Session) -> bool:
    raw = get_setting(session, "worker_heartbeat")
    if not raw:
        return False
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    return (utcnow() - as_utc(dt)).total_seconds() < max(10, get_settings().worker_heartbeat_seconds * 3 + 5)


def touch_worker_heartbeat(session: Session) -> None:
    set_setting(session, "worker_heartbeat", iso_z(utcnow()) or "")
    session.commit()


# --------------------------------------------------------------------------- CSV import (Buffer export)


def import_csv(session: Session, csv_bytes: bytes) -> dict:
    import csv
    import io
    import re

    text = csv_bytes.decode("utf-8-sig", errors="replace")
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if not reader.fieldnames:
        raise ServiceError("CSV vide ou sans en-tête.", code="invalid_csv")
    def _norm_key(key: str) -> str:
        return re.sub(r"[\s\-]+", "_", key.strip().lower())

    fields = {_norm_key(f): f for f in reader.fieldnames if f}
    if "title" not in fields and "texte" not in fields and "text" not in fields:
        raise ServiceError("Le CSV doit contenir au moins une colonne title (ou text).", code="invalid_csv")
    imported = 0
    skipped = 0
    for row in reader:
        norm = {_norm_key(k): (v or "").strip() for k, v in row.items() if k}
        title = (norm.get("title") or norm.get("text") or norm.get("texte") or "").strip()
        if not title:
            skipped += 1
            continue
        url = norm.get("youtube_url") or norm.get("link") or norm.get("url") or ""
        vid = norm.get("youtube_video_id") or norm.get("video_id") or ""
        if not vid and url:
            m = re.search(r"(?:youtu\.be/|shorts/|watch\?v=|live/)([A-Za-z0-9_-]{11})", url)
            if m:
                vid = m.group(1)
        if vid:
            url = url or f"https://www.youtube.com/shorts/{vid}"
        if vid and session.execute(select(Publication).where(Publication.youtube_video_id == vid)).scalars().first():
            skipped += 1
            continue
        if not vid and session.execute(
            select(Publication).where(
                Publication.source == "buffer_csv",
                Publication.youtube_video_id.is_(None),
                Publication.title == title[:100],
            )
        ).scalars().first():
            skipped += 1
            continue
        published_raw = norm.get("published_at") or norm.get("date") or norm.get("sent_at") or ""
        published_at = None
        if published_raw:
            try:
                published_at = as_utc(datetime.fromisoformat(published_raw.replace("Z", "+00:00")))
            except ValueError:
                published_at = None
        title = title[:100]
        tags = clean_tags([t for t in re.split(r"[, ]+", norm.get("tags") or "") if t.startswith("#") or t])
        tags = [t.lstrip("#") for t in tags if t.lstrip("#")]
        pub = Publication(
            source="buffer_csv",
            is_simulation=False,
            title=title,
            description=(norm.get("description") or "")[:5000],
            tags=tags[:30],
            category_id="24",
            language="en",
            privacy_status="public",
            publish_at=None,
            status=PUBLISHED if published_at or vid else DRAFT,
            youtube_video_id=vid or None,
            youtube_url=url or None,
            published_at=published_at,
            uploaded_at=published_at,
            thumbnail_status=THUMB_NONE,
        )
        session.add(pub)
        imported += 1
    session.commit()
    return {"imported": imported, "skipped": skipped}
