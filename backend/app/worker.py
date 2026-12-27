"""Persistent PostgreSQL/SQLite job worker: resumable uploads, processing poll, thumbnails, schedule sync."""
from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import quota, services, storage
from .config import get_settings
from .db import SessionLocal, init_db
from .logging_conf import setup_logging
from .models import (
    CANCELLED,
    FAILED,
    JOB_CANCELLED,
    JOB_DONE,
    JOB_FAILED,
    JOB_PENDING,
    JOB_PROCESS,
    JOB_RUNNING,
    JOB_STATUS_SYNC,
    JOB_THUMBNAIL,
    JOB_UPLOAD,
    PROCESSING,
    PUBLISHED,
    QUEUED,
    SCHEDULED,
    THUMB_FAILED,
    THUMB_PENDING,
    THUMB_SENT,
    UPLOADING,
    Channel,
    Job,
    Publication,
    utcnow,
)
from .timeutils import as_utc
from .youtube_api import (
    UploadStatus,
    YouTubeClient,
    YouTubeError,
    build_insert_metadata,
    make_youtube_client,
)

logger = logging.getLogger("towntube.worker")


def backoff_seconds(attempt: int) -> int:
    return min(3600, 15 * (2 ** max(0, attempt - 1)))


def retry_delay(attempt: int, *, quota_exceeded: bool = False, now: datetime | None = None) -> int:
    if quota_exceeded:
        _, reset_at = quota.pacific_day_bounds(now)
        wait = int((reset_at - (as_utc(now) or utcnow())).total_seconds()) + 60
        return max(60, min(wait, 24 * 3600))
    return backoff_seconds(attempt)


# --------------------------------------------------------------------------- queue


def recover_expired_leases(session: Session) -> int:
    now = utcnow()
    result = session.execute(
        update(Job)
        .where(Job.status == JOB_RUNNING, Job.lease_until.is_not(None), Job.lease_until < now)
        .values(status=JOB_PENDING, lease_owner=None, lease_until=None, updated_at=now, last_error="Reprise après expiration du bail")
    )
    session.commit()
    return int(result.rowcount or 0)


def claim_next_job(session: Session, worker_id: str) -> Job | None:
    now = utcnow()
    stmt = (
        select(Job)
        .where(Job.status == JOB_PENDING, Job.available_at <= now)
        .order_by(Job.available_at, Job.created_at)
        .limit(1)
    )
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    job = session.execute(stmt).scalars().first()
    if job is None:
        return None
    job.status = JOB_RUNNING
    job.lease_owner = worker_id
    job.lease_until = now + timedelta(seconds=get_settings().worker_lease_seconds)
    job.updated_at = now
    session.commit()
    session.refresh(job)
    return job


def enqueue_due_scheduled(session: Session) -> int:
    now = utcnow()
    due = list(
        session.execute(
            select(Publication).where(
                Publication.status == SCHEDULED,
                Publication.publish_at.is_not(None),
                Publication.publish_at <= now,
                Publication.youtube_video_id.is_not(None),
            )
        ).scalars().all()
    )
    created = 0
    for pub in due:
        active = session.execute(
            select(Job).where(
                Job.publication_id == pub.id,
                Job.type == JOB_STATUS_SYNC,
                Job.status.in_((JOB_PENDING, JOB_RUNNING)),
            )
        ).scalars().first()
        if active:
            continue
        services.enqueue_job(session, pub.id, JOB_STATUS_SYNC, delay_seconds=0, max_attempts=30)
        created += 1
    if created:
        session.commit()
    return created


def _mark_job_done(session: Session, job: Job, pub: Publication | None = None) -> None:
    now = utcnow()
    job.status = JOB_DONE
    job.lease_owner = None
    job.lease_until = None
    job.updated_at = now
    if pub is not None:
        pub.updated_at = now


def _log_api(
    session: Session,
    method: str,
    units: int,
    pub_id: str | None,
    *,
    http_status: int | None = 200,
    quota_error: bool = False,
    detail: str | None = None,
) -> None:
    quota.log_usage(
        session,
        method,
        units,
        publication_id=pub_id,
        http_status=http_status,
        quota_error=quota_error,
        detail=detail,
    )


def _get_channel_or_fail(session: Session) -> Channel:
    channel = services.get_channel(session)
    if channel is None:
        raise YouTubeError(
            "Aucune chaîne YouTube connectée. Connectez votre chaîne dans Paramètres.",
            code="not_connected",
        )
    if channel.status != "connected":
        raise YouTubeError(
            "Autorisation YouTube expirée ou révoquée. Reconnectez votre chaîne dans Paramètres.",
            code="reauth_required",
            requires_reauth=True,
        )
    return channel


def _call(session: Session, channel: Channel, fn):
    """Refresh the access token once if Google answers 401."""
    token = services.get_access_token(session, channel)
    try:
        return fn(token)
    except YouTubeError as exc:
        if exc.http_status == 401:
            token = services.get_access_token(session, channel, force_refresh=True)
            return fn(token)
        raise


def _cleanup_source(session: Session, pub: Publication) -> None:
    if get_settings().cleanup_source_after_upload and pub.stored_video_path:
        storage.delete(pub.stored_video_path)
        pub.stored_video_path = None
        pub.source_cleaned_at = utcnow()


def _finish_upload(session: Session, job: Job, pub: Publication, video: dict[str, Any]) -> None:
    video_id = video.get("id")
    if not video_id:
        raise YouTubeError("YouTube n'a pas renvoyé d'identifiant vidéo.", code="missing_video_id", retryable=True)
    now = utcnow()
    pub.youtube_video_id = str(video_id)
    vid = str(video_id)
    pub.youtube_url = f"simulation://video/{vid}" if vid.startswith("sim") else f"https://youtu.be/{vid}"
    pub.uploaded_at = now
    processing = ((video.get("processingDetails") or {}).get("processingStatus")) or "processing"
    pub.youtube_processing_status = processing
    privacy = ((video.get("status") or {}).get("privacyStatus")) or ("private" if pub.publish_at else pub.privacy_status)
    pub.youtube_privacy_status = privacy
    pub.upload_offset = pub.upload_total or pub.video_size
    pub.upload_session_uri = None
    pub.status = PROCESSING
    pub.last_error = None
    pub.error_code = None
    pub.attempts = 0
    pub.next_attempt_at = None
    _cleanup_source(session, pub)
    _mark_job_done(session, job, pub)
    services.enqueue_job(session, pub.id, JOB_PROCESS, delay_seconds=2, max_attempts=60)
    session.commit()


def _handle_upload(session: Session, job: Job, pub: Publication) -> None:
    if pub.cancel_requested or pub.status == CANCELLED:
        pub.status = CANCELLED
        _mark_job_done(session, job, pub)
        job.status = JOB_CANCELLED
        session.commit()
        return
    if pub.youtube_video_id:
        # Anti-duplicate: an upload already exists, never create a second video.
        pub.status = PROCESSING
        _mark_job_done(session, job, pub)
        services.enqueue_job(session, pub.id, JOB_PROCESS, delay_seconds=1, max_attempts=60)
        session.commit()
        return
    channel = _get_channel_or_fail(session)
    client = make_youtube_client()
    file_path = storage.resolve(pub.stored_video_path) if pub.stored_video_path else None
    if file_path is None or not file_path.is_file():
        raise YouTubeError(
            "Fichier vidéo local introuvable : impossible de reprendre l'envoi.",
            code="missing_video_file",
            retryable=False,
        )
    total = file_path.stat().st_size
    mime = pub.video_mime or "video/mp4"
    settings = get_settings()
    chunk_size = max(256 * 1024, int(settings.upload_chunk_size))
    # Google requires chunk sizes to be a multiple of 256 KB (except the final chunk).
    chunk_size -= chunk_size % (256 * 1024)

    if pub.status != UPLOADING:
        pub.status = UPLOADING
        pub.updated_at = utcnow()
        if not pub.upload_total:
            pub.upload_total = total
        session.commit()

    if not pub.upload_session_uri:
        metadata = build_insert_metadata(
            title=pub.title,
            description=pub.description,
            tags=list(pub.tags or []),
            category_id=pub.category_id,
            language=pub.language,
            privacy_status=pub.privacy_status,
            publish_at=as_utc(pub.publish_at),
        )
        try:
            session_uri = _call(session, channel, lambda tok: client.initiate_resumable(tok, metadata, total, mime))
            _log_api(session, "videos.insert", 1600, pub.id, http_status=200)
        except YouTubeError as exc:
            _log_api(
                session,
                "videos.insert",
                0,
                pub.id,
                http_status=exc.http_status,
                quota_error=exc.quota_exceeded,
                detail=exc.message,
            )
            session.commit()
            raise
        pub.upload_session_uri = session_uri
        pub.upload_offset = 0
        pub.upload_total = total
        session.commit()
    else:
        # Resume: ask Google how many bytes were really received.
        try:
            status = _call(session, channel, lambda tok: client.query_upload_status(pub.upload_session_uri, tok, total))
        except YouTubeError as exc:
            if exc.code == "upload_session_expired":
                pub.upload_session_uri = None
                pub.upload_offset = 0
                session.commit()
                raise YouTubeError(
                    "Session d'upload expirée : un nouvel envoi complet reprend automatiquement.",
                    code="upload_session_expired",
                    http_status=404,
                    retryable=True,
                ) from exc
            raise
        if status.done:
            _finish_upload(session, job, pub, status.video or {})
            return
        pub.upload_offset = max(0, min(int(status.offset), total))
        pub.upload_total = total
        session.commit()

    while True:
        session.refresh(pub)
        if pub.cancel_requested or pub.status == CANCELLED:
            pub.status = CANCELLED
            _mark_job_done(session, job, pub)
            job.status = JOB_CANCELLED
            session.commit()
            return
        offset = int(pub.upload_offset or 0)
        with open(file_path, "rb") as fh:
            fh.seek(offset)
            data = fh.read(chunk_size)
        if not data:
            if offset >= total:
                status = _call(session, channel, lambda tok: client.query_upload_status(pub.upload_session_uri, tok, total))
                if status.done:
                    _finish_upload(session, job, pub, status.video or {})
                    return
            raise YouTubeError(
                "Envoi interrompu avant la fin du fichier. Reprise automatique.",
                code="upload_incomplete",
                retryable=True,
            )
        try:
            status = _call(
                session,
                channel,
                lambda tok: client.upload_chunk(
                    pub.upload_session_uri, tok, data, offset, total, mime
                ),
            )
        except YouTubeError as exc:
            if exc.code == "upload_session_expired":
                pub.upload_session_uri = None
                pub.upload_offset = 0
                session.commit()
                raise YouTubeError(
                    "Session d'upload expirée : un nouvel envoi complet reprend automatiquement.",
                    code="upload_session_expired",
                    http_status=404,
                    retryable=True,
                ) from exc
            raise
        if status.done:
            _finish_upload(session, job, pub, status.video or {})
            return
        new_offset = int(status.offset or 0)
        if new_offset <= offset:
            raise YouTubeError(
                "Google n'a pas confirmé la réception du bloc vidéo. Reprise automatique.",
                code="chunk_not_acknowledged",
                retryable=True,
            )
        pub.upload_offset = min(new_offset, total)
        pub.upload_total = total
        pub.updated_at = utcnow()
        # Persist progress after every chunk so a crash/restart can resume.
        session.commit()


def _handle_process(session: Session, job: Job, pub: Publication) -> None:
    if pub.cancel_requested or pub.status == CANCELLED:
        if pub.youtube_video_id:
            channel = _get_channel_or_fail(session)
            try:
                services._youtube_cancel_schedule(session, channel, pub, target_status=CANCELLED)
            except services.ServiceError as exc:
                retryable = exc.code in ("quota_exceeded", "rate_limited", "google_temporary_error", "network_error")
                raise YouTubeError(exc.message, code=exc.code, retryable=retryable) from exc
            job_mark = session.get(Job, job.id)
            if job_mark is not None and job_mark.status == JOB_RUNNING:
                job_mark.status = JOB_CANCELLED
                job_mark.lease_owner = None
                job_mark.lease_until = None
                job_mark.updated_at = utcnow()
            session.commit()
            return
        pub.status = CANCELLED
        _mark_job_done(session, job, pub)
        job.status = JOB_CANCELLED
        session.commit()
        return
    if not pub.youtube_video_id:
        raise YouTubeError("Aucune vidéo YouTube associée : relancez l'upload.", code="missing_video_id", retryable=False)
    channel = _get_channel_or_fail(session)
    client = make_youtube_client()
    try:
        video = _call(
            session,
            channel,
            lambda tok: client.get_video(tok, pub.youtube_video_id, parts="processingDetails,status,snippet"),
        )
        _log_api(session, "videos.list", 1, pub.id, http_status=200)
    except YouTubeError as exc:
        _log_api(
            session,
            "videos.list",
            0,
            pub.id,
            http_status=exc.http_status,
            quota_error=exc.quota_exceeded,
            detail=exc.message,
        )
        session.commit()
        raise
    if video is None:
        raise YouTubeError(
            "Vidéo introuvable sur YouTube (supprimée ou accès refusé).",
            code="video_not_found",
            retryable=False,
        )
    now = utcnow()
    processing = ((video.get("processingDetails") or {}).get("processingStatus")) or "processing"
    pub.youtube_processing_status = processing
    pub.youtube_privacy_status = ((video.get("status") or {}).get("privacyStatus")) or pub.youtube_privacy_status
    if processing == "succeeded":
        pub.last_error = None
        pub.error_code = None
        pub.attempts = 0
        pub.next_attempt_at = None
        if pub.publish_at:
            publish_at = as_utc(pub.publish_at)
            if publish_at and publish_at <= now and pub.youtube_privacy_status in ("public", "unlisted"):
                pub.status = PUBLISHED
                pub.published_at = publish_at
                pub.privacy_status = pub.youtube_privacy_status
            else:
                pub.status = SCHEDULED
                pub.published_at = None
                pub.privacy_status = "private"
            pub.youtube_publish_at = publish_at
        else:
            pub.status = PUBLISHED
            pub.published_at = now
            pub.youtube_publish_at = None
        _mark_job_done(session, job, pub)
        if pub.stored_thumbnail_path and storage.exists(pub.stored_thumbnail_path):
            pub.thumbnail_status = THUMB_PENDING
            services.enqueue_job(session, pub.id, JOB_THUMBNAIL, delay_seconds=1, max_attempts=3)
        _cleanup_source(session, pub)
        session.commit()
        return
    if processing in ("failed", "terminated"):
        raise YouTubeError(
            f"YouTube a échoué le traitement de la vidéo (statut: {processing}).",
            code="processing_failed",
            retryable=False,
        )
    # Still processing: re-queue the same job with a short delay (no new video!).
    attempts = (job.attempts or 0) + 1
    if attempts >= (job.max_attempts or 60):
        raise YouTubeError(
            "Traitement YouTube trop long : vérifiez la vidéo dans YouTube Studio puis réessayez.",
            code="processing_timeout",
            retryable=False,
        )
    delay = min(60, 10 + attempts * 2)
    job.attempts = attempts
    job.status = JOB_PENDING
    job.available_at = now + timedelta(seconds=delay)
    job.lease_owner = None
    job.lease_until = None
    job.last_error = f"Traitement en cours (statut YouTube: {processing})"
    job.updated_at = now
    pub.status = PROCESSING
    pub.updated_at = now
    session.commit()


def _handle_thumbnail(session: Session, job: Job, pub: Publication) -> None:
    if pub.status == CANCELLED:
        _mark_job_done(session, job, pub)
        job.status = JOB_CANCELLED
        session.commit()
        return
    if not pub.youtube_video_id:
        raise YouTubeError("Aucune vidéo YouTube associée.", code="missing_video_id")
    if pub.youtube_processing_status != "succeeded":
        raise YouTubeError(
            "Miniature non envoyée : la vidéo n'a pas encore fini son traitement YouTube.",
            code="not_processed",
        )
    path = storage.resolve(pub.stored_thumbnail_path) if pub.stored_thumbnail_path else None
    if path is None or not path.is_file():
        raise YouTubeError("Fichier de miniature introuvable.", code="missing_thumbnail")
    channel = _get_channel_or_fail(session)
    client = make_youtube_client()
    image = path.read_bytes()
    try:
        _call(
            session,
            channel,
            lambda tok: client.set_thumbnail(tok, pub.youtube_video_id, image, pub.thumbnail_mime or "image/png"),
        )
        _log_api(session, "thumbnails.set", 50, pub.id, http_status=200)
    except YouTubeError as exc:
        _log_api(
            session,
            "thumbnails.set",
            0,
            pub.id,
            http_status=exc.http_status,
            quota_error=exc.quota_exceeded,
            detail=exc.message,
        )
        attempts = (job.attempts or 0) + 1
        now = utcnow()
        pub.thumbnail_error = exc.message
        job.last_error = exc.message
        job.attempts = attempts
        if exc.requires_reauth:
            channel.status = "reauth_required"
            channel.last_error = exc.message
        retryable = bool(exc.retryable and attempts < (job.max_attempts or 3) and not exc.requires_reauth)
        if retryable:
            job.status = JOB_PENDING
            job.available_at = now + timedelta(seconds=retry_delay(attempts, quota_exceeded=exc.quota_exceeded, now=now))
            job.lease_owner = None
            job.lease_until = None
            job.updated_at = now
            pub.thumbnail_status = THUMB_PENDING
            pub.updated_at = now
        else:
            job.status = JOB_FAILED
            job.lease_owner = None
            job.lease_until = None
            job.updated_at = now
            pub.thumbnail_status = THUMB_FAILED
            pub.updated_at = now
        session.commit()
        return
    pub.thumbnail_status = THUMB_SENT
    pub.thumbnail_error = None
    _mark_job_done(session, job, pub)
    session.commit()


def _handle_status_sync(session: Session, job: Job, pub: Publication) -> None:
    if pub.status != SCHEDULED or not pub.youtube_video_id:
        _mark_job_done(session, job, pub)
        session.commit()
        return
    channel = _get_channel_or_fail(session)
    client = make_youtube_client()
    try:
        video = _call(session, channel, lambda tok: client.get_video(tok, pub.youtube_video_id, parts="status,processingDetails"))
        _log_api(session, "videos.list", 1, pub.id, http_status=200)
    except YouTubeError as exc:
        _log_api(
            session,
            "videos.list",
            0,
            pub.id,
            http_status=exc.http_status,
            quota_error=exc.quota_exceeded,
            detail=exc.message,
        )
        session.commit()
        raise
    now = utcnow()
    if video is None:
        raise YouTubeError("Vidéo introuvable sur YouTube.", code="video_not_found", retryable=False)
    privacy = ((video.get("status") or {}).get("privacyStatus")) or "private"
    pub.youtube_privacy_status = privacy
    if privacy in ("public", "unlisted"):
        pub.status = PUBLISHED
        pub.published_at = as_utc(pub.publish_at) or now
        pub.privacy_status = privacy
        pub.last_error = None
        pub.error_code = None
        pub.next_attempt_at = None
        _mark_job_done(session, job, pub)
        session.commit()
        return
    attempts = (job.attempts or 0) + 1
    if attempts >= (job.max_attempts or 30):
        raise YouTubeError(
            "YouTube n'a pas publié la vidéo à l'heure prévue (elle est toujours privée). "
            "Vérifiez dans YouTube Studio puis réessayez.",
            code="publish_not_confirmed",
            retryable=False,
        )
    job.attempts = attempts
    job.status = JOB_PENDING
    job.available_at = now + timedelta(seconds=120)
    job.lease_owner = None
    job.lease_until = None
    job.last_error = "Vidéo encore privée sur YouTube, vérification dans 2 min"
    job.updated_at = now
    pub.updated_at = now
    session.commit()


def _fail_job(session: Session, job_id: str, pub_id: str, exc: YouTubeError) -> None:
    job = session.get(Job, job_id)
    pub = session.get(Publication, pub_id)
    if job is None or pub is None:
        return
    now = utcnow()
    attempts = (job.attempts or 0) + 1
    job.attempts = attempts
    job.last_error = (exc.message or str(exc))[:1000]
    job.lease_owner = None
    job.lease_until = None
    job.updated_at = now
    retryable = bool(exc.retryable and not exc.requires_reauth and attempts < (job.max_attempts or 5))
    pub.last_error = (exc.message or str(exc))[:1000]
    pub.error_code = exc.code
    pub.attempts = attempts
    pub.updated_at = now
    if exc.requires_reauth:
        channel = services.get_channel(session)
        if channel is not None:
            channel.status = "reauth_required"
            channel.last_error = exc.message
    if job.type == JOB_THUMBNAIL:
        # A thumbnail failure must NEVER fail the video publication or restart the upload.
        pub.thumbnail_error = (exc.message or str(exc))[:1000]
        if exc.requires_reauth:
            channel = services.get_channel(session)
            if channel is not None:
                channel.status = "reauth_required"
                channel.last_error = exc.message
        if retryable:
            delay = retry_delay(attempts, quota_exceeded=exc.quota_exceeded, now=now)
            job.status = JOB_PENDING
            job.available_at = now + timedelta(seconds=delay)
            pub.thumbnail_status = THUMB_PENDING
            pub.last_error = None
            pub.error_code = None
        else:
            job.status = JOB_FAILED
            pub.thumbnail_status = THUMB_FAILED
        session.commit()
        logger.warning(
            "thumbnail job failed job_id=%s pub_id=%s code=%s retryable=%s msg=%s",
            job.id, pub.id, exc.code, retryable, exc.message[:200],
        )
        return
    if job.type == JOB_STATUS_SYNC and retryable:
        # Still scheduled on YouTube: retry the check later without failing the publication.
        delay = retry_delay(attempts, quota_exceeded=exc.quota_exceeded, now=now)
        job.status = JOB_PENDING
        job.available_at = now + timedelta(seconds=delay)
        pub.next_attempt_at = job.available_at
        session.commit()
        logger.warning("status sync deferred job_id=%s pub_id=%s msg=%s", job.id, pub.id, exc.message[:200])
        return
    if retryable:
        delay = retry_delay(attempts, quota_exceeded=exc.quota_exceeded, now=now)
        next_at = now + timedelta(seconds=delay)
        job.status = JOB_PENDING
        job.available_at = next_at
        pub.next_attempt_at = next_at
        if job.type == JOB_UPLOAD:
            pub.status = QUEUED
        elif job.type == JOB_PROCESS:
            pub.status = PROCESSING
    else:
        job.status = JOB_FAILED
        pub.next_attempt_at = None
        pub.status = FAILED
    session.commit()
    logger.warning(
        "job failed job_id=%s type=%s pub_id=%s code=%s retryable=%s attempts=%d msg=%s",
        job.id, job.type, pub.id, exc.code, retryable, attempts, exc.message[:200],
    )


def process_next_job(session: Session, worker_id: str = "worker") -> bool:
    job = claim_next_job(session, worker_id)
    if job is None:
        return False
    job_id, pub_id, job_type = job.id, job.publication_id, job.type
    try:
        pub = session.get(Publication, pub_id)
        if pub is None:
            raise YouTubeError("Publication introuvable pour cette tâche.", code="publication_missing")
        if job_type == JOB_UPLOAD:
            _handle_upload(session, job, pub)
        elif job_type == JOB_PROCESS:
            _handle_process(session, job, pub)
        elif job_type == JOB_THUMBNAIL:
            _handle_thumbnail(session, job, pub)
        elif job_type == JOB_STATUS_SYNC:
            _handle_status_sync(session, job, pub)
        else:
            raise YouTubeError(f"Type de tâche inconnu: {job_type}", code="unknown_job_type")
    except YouTubeError as exc:
        session.rollback()
        _fail_job(session, job_id, pub_id, exc)
    except services.ServiceError as exc:
        session.rollback()
        _fail_job(session, job_id, pub_id, YouTubeError(exc.message, code=exc.code, retryable=False))
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        logger.exception("unexpected worker error job=%s", job_id)
        _fail_job(
            session,
            job_id,
            pub_id,
            YouTubeError(f"Erreur interne du worker: {type(exc).__name__}: {str(exc)[:200]}", code="internal_error", retryable=False),
        )
    return True


def drain_jobs(session: Session, *, worker_id: str = "test", max_iterations: int = 50) -> int:
    """Test helper: process jobs until no more pending jobs are due (ignores future retries)."""
    count = 0
    while count < max_iterations and process_next_job(session, worker_id):
        count += 1
    return count


_stop = False


def _handle_stop(signum, _frame):
    global _stop
    _stop = True
    logger.info("worker stop signal=%s", signum)


def _worker_loop(
    *,
    worker_id: str,
    should_stop: Callable[[], bool],
    wait: Callable[[float], Any],
    init_database: bool,
) -> None:
    setup_logging()
    if init_database:
        init_db()
    settings = get_settings()
    removed = storage.cleanup_orphan_parts()
    logger.info("worker started id=%s simulation=%s orphan_parts_removed=%d", worker_id, settings.simulation_mode, removed)
    last_hb = 0.0
    last_recover = 0.0
    last_reconcile = 0.0
    last_cleanup = time.monotonic()
    while not should_stop():
        now_mono = time.monotonic()
        did = False
        with SessionLocal() as session:
            try:
                if now_mono - last_hb >= settings.worker_heartbeat_seconds:
                    services.touch_worker_heartbeat(session)
                    if settings.worker_heartbeat_file:
                        try:
                            with open(settings.worker_heartbeat_file, "w", encoding="utf-8") as fh:
                                fh.write(str(time.time()))
                        except OSError:
                            pass
                    last_hb = now_mono
                if now_mono - last_recover >= 15:
                    recovered = recover_expired_leases(session)
                    if recovered:
                        logger.warning("recovered expired leases count=%d", recovered)
                    last_recover = now_mono
                if now_mono - last_reconcile >= 10:
                    enqueue_due_scheduled(session)
                    last_reconcile = now_mono
                if now_mono - last_cleanup >= 3600:
                    storage.cleanup_orphan_parts()
                    last_cleanup = now_mono
                did = process_next_job(session, worker_id)
            except Exception:  # noqa: BLE001
                session.rollback()
                logger.exception("worker loop error")
        if not did:
            wait(settings.worker_poll_seconds)
    logger.info("worker stopped id=%s", worker_id)


def run_worker() -> None:
    global _stop
    _stop = False
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    _worker_loop(
        worker_id=worker_id,
        should_stop=lambda: _stop,
        wait=time.sleep,
        init_database=True,
    )


def start_embedded_worker() -> tuple[threading.Thread, threading.Event]:
    """Run the job worker inside the API process (single-service hosting, e.g. Render free).

    Same persistent queue, leases, backoff, heartbeat and recovery as the standalone worker.
    Call the returned event's ``set()`` then join the thread to stop it cleanly.
    """
    stop_event = threading.Event()
    worker_id = f"{socket.gethostname()}-{os.getpid()}-embedded"
    thread = threading.Thread(
        target=_worker_loop,
        kwargs={
            "worker_id": worker_id,
            "should_stop": stop_event.is_set,
            "wait": stop_event.wait,
            "init_database": False,
        },
        name="towntube-worker",
        daemon=True,
    )
    thread.start()
    return thread, stop_event


if __name__ == "__main__":
    run_worker()
