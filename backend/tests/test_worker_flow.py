"""End-to-end publication flow tests: real-mode code path with mocked Google HTTP + simulation mode."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import quota, services, storage, worker
from app.config import reset_settings_cache
from app.db import SessionLocal, reset_db_state
from app.main import app
from app.models import Job, Publication, utcnow
from app.youtube_api import YouTubeClient, set_client_factory

from .conftest import (
    make_jpeg_bytes,
    make_png_bytes,
    sample_video_bytes,
    upload_publication,
)
from .test_youtube_client import YouTubeMockServer


def _install_mock(monkeypatch, server: YouTubeMockServer) -> None:
    def factory():
        return YouTubeClient(transport=httpx.MockTransport(server.handler))

    set_client_factory(factory)


def _advance_pending_jobs(db) -> int:
    result = db.execute(
        update(Job)
        .where(Job.status == "PENDING")
        .values(available_at=utcnow() - timedelta(seconds=1))
    )
    db.commit()
    return int(result.rowcount or 0)


def run_worker(db, *, advance: bool = True, max_iterations: int = 80) -> int:
    count = 0
    for _ in range(max_iterations):
        if advance:
            _advance_pending_jobs(db)
        if not worker.process_next_job(db, "test-worker"):
            break
        count += 1
    return count


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- full flow


def test_full_upload_publish_edit(real_env, real_client, monkeypatch):
    server = YouTubeMockServer()
    _install_mock(monkeypatch, server)
    with SessionLocal() as db:
        from .conftest import insert_channel

        insert_channel(db)

    with TestClient(app) as client:
        video_bytes = sample_video_bytes(700 * 1024)
        r = upload_publication(
            client,
            title="Titre initial",
            description="Ligne 1\nLigne 2\nhttps://example.com",
            tags="robots, test, #short",
            privacy_status="public",
            video=video_bytes,
            thumbnail=make_jpeg_bytes(),
            client_token="tok-123",
        )
        assert r.status_code == 201, r.text
        pub = r.json()
        pub_id = pub["id"]
        assert pub["status"] == "DRAFT"
        assert pub["title"] == "Titre initial"
        assert pub["tags"] == ["robots", "test", "short"]
        assert pub["privacy_status"] == "public"
        assert pub["video_available"] is True
        assert pub["video_size"] == len(video_bytes)
        assert pub["thumbnail_available"] is True
        assert pub["thumbnail_status"] == "PENDING"
        assert pub["upload_progress"] == 0

        # Idempotent create with same client_token returns the same draft (no duplicate).
        r2 = upload_publication(client, title="Autre titre ignoré", client_token="tok-123")
        assert r2.status_code == 201 and r2.json()["id"] == pub_id
        assert len(list(storage.root().joinpath("videos").glob("*.mp4"))) == 1

        # Local preview endpoints (served by backend, supports Range for <video> seeking).
        rv = client.get(f"/api/publications/{pub_id}/video")
        assert rv.status_code == 200 and rv.content == video_bytes
        rr = client.get(f"/api/publications/{pub_id}/video", headers={"Range": "bytes=0-99"})
        assert rr.status_code == 206 and len(rr.content) == 100 and rr.content == video_bytes[:100]
        rt = client.get(f"/api/publications/{pub_id}/thumbnail")
        assert rt.status_code == 200 and rt.headers["content-type"].startswith("image/jpeg")

        # Edit draft locally (no YouTube call, nothing sent yet).
        r = client.patch(f"/api/publications/{pub_id}", json={"title": "Titre modifié"})
        assert r.status_code == 200 and r.json()["title"] == "Titre modifié"
        assert server.update_calls == []

        # Queue immediate publication.
        r = client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"})
        assert r.status_code == 200 and r.json()["status"] == "QUEUED"
        # Cannot edit while queued/uploading? QUEUED is not blocked yet; once processed it changes.
        # Queue again -> conflict (not a draft anymore).
        assert client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"}).status_code == 409

        with SessionLocal() as db:
            run_worker(db)

        r = client.get(f"/api/publications/{pub_id}")
        pub = r.json()
        assert pub["status"] == "PUBLISHED", pub
        assert pub["youtube_video_id"] == "vid00000001"
        assert pub["youtube_url"] == "https://youtu.be/vid00000001"
        assert pub["youtube_processing_status"] == "succeeded"
        assert pub["privacy_status"] == "public"
        assert pub["upload_offset"] == len(video_bytes) == pub["upload_total"]
        assert pub["upload_progress"] == 100
        assert pub["source_cleaned"] is True
        assert pub["video_available"] is False
        assert pub["thumbnail_status"] == "SENT"
        assert pub["last_error"] is None
        assert pub["published_at"] is not None
        assert pub["uploaded_at"] is not None
        assert pub["jobs"]

        # One resumable session, one video, 3 chunks of 256 KiB, thumbnail after processing.
        assert server.session_seq == 1
        assert len(server.videos) == 1
        assert server.thumbnail_calls == ["vid00000001"]
        assert server.thumbnail_before_processed is False
        yt = server.videos["vid00000001"]
        assert yt["snippet"]["title"] == "Titre modifié"
        assert yt["snippet"]["description"] == "Ligne 1\nLigne 2\nhttps://example.com"
        assert yt["snippet"]["tags"] == ["robots", "test", "short"]
        assert yt["snippet"]["categoryId"] == "24"
        assert yt["status"]["privacyStatus"] == "public"
        assert "publishAt" not in yt["status"]

        # Local source video cleaned after confirmation, thumbnail kept.
        assert list(storage.root().joinpath("videos").glob("*")) == []
        assert len(list(storage.root().joinpath("thumbnails").glob("*"))) == 1
        assert client.get(f"/api/publications/{pub_id}/video").status_code == 404
        assert client.get(f"/api/publications/{pub_id}/thumbnail").status_code == 200

        # Quota estimate: videos.insert 1600 + 2x videos.list (1 each) + thumbnails.set 50.
        q = client.get("/api/quota").json()
        assert q["uploads_used"] == 1
        assert q["by_method"]["videos.insert"]["units"] == 1600
        assert q["by_method"]["videos.list"]["calls"] == 2
        assert q["by_method"]["thumbnails.set"]["units"] == 50
        assert q["units_used"] == 1652
        assert q["units_remaining"] == 10000 - 1652
        assert q["reset_at"].endswith("Z")

        # ---- Edit title/description of the published video: merged videos.update, no re-upload.
        previous_updates = len(server.update_calls)
        r = client.patch(f"/api/publications/{pub_id}", json={"title": "Nouveau titre publié"})
        assert r.status_code == 200, r.text
        assert r.json()["title"] == "Nouveau titre publié"
        assert len(server.update_calls) == previous_updates + 1
        body = server.update_calls[-1]
        assert body["id"] == "vid00000001"
        assert body["snippet"]["title"] == "Nouveau titre publié"
        assert body["snippet"]["categoryId"] == "24"
        assert body["snippet"]["description"] == "Ligne 1\nLigne 2\nhttps://example.com"
        assert body["snippet"]["tags"] == ["robots", "test", "short"]
        # Existing visibility is preserved when not explicitly changed.
        assert body["status"]["privacyStatus"] == "public"
        assert "publishAt" not in body["status"]
        assert server.videos["vid00000001"]["snippet"]["title"] == "Nouveau titre publié"
        assert server.session_seq == 1

        # Explicit visibility change on a published video.
        r = client.patch(f"/api/publications/{pub_id}", json={"privacy_status": "unlisted"})
        assert r.status_code == 200 and r.json()["privacy_status"] == "unlisted"
        assert server.videos["vid00000001"]["status"]["privacyStatus"] == "unlisted"

        # Scheduling an already published video is refused.
        r = client.patch(
            f"/api/publications/{pub_id}",
            json={"publish_at": _iso(utcnow() + timedelta(days=1))},
        )
        assert r.status_code == 409
        assert r.json()["code"] == "invalid_schedule"

        # Validation: title > 100 chars / forbidden chars.
        assert client.patch(f"/api/publications/{pub_id}", json={"title": "x" * 101}).status_code == 400
        assert client.patch(f"/api/publications/{pub_id}", json={"title": "a < b"}).status_code == 400
        assert client.patch(f"/api/publications/{pub_id}", json={"title": "   "}).status_code in (400, 422)

        # Never delete YouTube videos: local delete refused when a YouTube id exists.
        r = client.delete(f"/api/publications/{pub_id}")
        assert r.status_code == 409 and r.json()["code"] == "has_youtube_video"
        assert "vid00000001" in server.videos
        assert not any(req.method == "DELETE" for req in server.requests)

        # Cancel a published video refused.
        r = client.post(f"/api/publications/{pub_id}/cancel")
        assert r.status_code == 409 and r.json()["code"] == "already_published"

        # Dashboard reflects the published video.
        dash = client.get("/api/dashboard").json()
        assert dash["counts"]["PUBLISHED"] == 1
        assert dash["recent"][0]["id"] == pub_id
        assert dash["channel"]["title"] == "Chaîne de test"


# --------------------------------------------------------------------------- scheduling


def test_schedule_reschedule_cancel_and_publish_sync(real_env, real_client, monkeypatch):
    server = YouTubeMockServer()
    _install_mock(monkeypatch, server)
    with SessionLocal() as db:
        from .conftest import insert_channel

        insert_channel(db)

    with TestClient(app) as client:
        when = (utcnow() + timedelta(hours=3)).replace(microsecond=0)
        r = upload_publication(
            client,
            title="Vidéo programmée",
            description="Desc",
            tags="a,b",
            privacy_status="public",  # schedule must force private
            publish_at=_iso(when),
            thumbnail=make_jpeg_bytes(),
        )
        assert r.status_code == 201, r.text
        pub = r.json()
        pub_id = pub["id"]
        assert pub["privacy_status"] == "private"  # forced by scheduling rule
        assert pub["publish_at"] == _iso(when)
        assert pub["status"] == "DRAFT"

        # Queue schedule missing date -> 400.
        r = client.post(f"/api/publications/{pub_id}/queue", json={"mode": "schedule"})
        assert r.status_code == 400 and r.json()["code"] == "missing_schedule"
        # Queue schedule with a past date -> 400.
        r = client.post(
            f"/api/publications/{pub_id}/queue",
            json={"mode": "schedule", "publish_at": _iso(utcnow() - timedelta(minutes=5))},
        )
        assert r.status_code == 400 and r.json()["code"] == "invalid_schedule"

        r = client.post(
            f"/api/publications/{pub_id}/queue",
            json={"mode": "schedule", "publish_at": _iso(when)},
        )
        assert r.status_code == 200 and r.json()["status"] == "QUEUED"

        with SessionLocal() as db:
            run_worker(db)

        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "SCHEDULED", pub
        assert pub["publish_at"] == _iso(when)
        assert pub["published_at"] is None
        assert pub["privacy_status"] == "private"
        assert pub["youtube_publish_at"] == _iso(when)
        assert pub["thumbnail_status"] == "SENT"
        assert server.session_seq == 1
        yt = server.videos["vid00000001"]
        assert yt["status"]["privacyStatus"] == "private"
        assert yt["status"]["publishAt"] == _iso(when)
        # Upload metadata also carried private + publishAt.
        sess_meta = server.sessions["sess1"]["metadata"]
        assert sess_meta["status"]["privacyStatus"] == "private"
        assert sess_meta["status"]["publishAt"] == _iso(when)
        assert server.thumbnail_calls == ["vid00000001"]

        # Reschedule (e.g. drag & drop in the calendar): private + new publishAt.
        new_when = (utcnow() + timedelta(days=2)).replace(microsecond=0)
        r = client.patch(f"/api/publications/{pub_id}", json={"publish_at": _iso(new_when)})
        assert r.status_code == 200, r.text
        pub = r.json()
        assert pub["status"] == "SCHEDULED"
        assert pub["publish_at"] == _iso(new_when)
        assert pub["privacy_status"] == "private"
        body = server.update_calls[-1]
        assert body["status"]["privacyStatus"] == "private"
        assert body["status"]["publishAt"] == _iso(new_when)
        assert body["snippet"]["title"] == "Vidéo programmée"
        assert body["snippet"]["categoryId"] == "24"
        assert server.videos["vid00000001"]["status"]["publishAt"] == _iso(new_when)
        assert server.session_seq == 1  # no re-upload

        # Title edit on scheduled video keeps the schedule.
        r = client.patch(f"/api/publications/{pub_id}", json={"title": "Titre programmé modifié"})
        assert r.status_code == 200
        assert server.update_calls[-1]["status"]["publishAt"] == _iso(new_when)
        assert server.update_calls[-1]["status"]["privacyStatus"] == "private"
        assert server.update_calls[-1]["snippet"]["title"] == "Titre programmé modifié"

        # A past date on a scheduled video is refused.
        r = client.patch(
            f"/api/publications/{pub_id}",
            json={"publish_at": _iso(utcnow() - timedelta(hours=1))},
        )
        assert r.status_code == 400 and r.json()["code"] == "invalid_schedule"

        # Cancel the schedule: publishAt removed via videos.update, video kept (private) on YouTube.
        r = client.post(f"/api/publications/{pub_id}/cancel")
        assert r.status_code == 200, r.text
        pub = r.json()
        assert pub["status"] == "CANCELLED"
        assert pub["youtube_publish_at"] is None
        body = server.update_calls[-1]
        assert body["status"]["privacyStatus"] == "private"
        assert "publishAt" not in body["status"]
        assert server.videos["vid00000001"]["status"]["privacyStatus"] == "private"
        assert server.videos["vid00000001"]["status"].get("publishAt") is None
        assert "vid00000001" in server.videos  # never deleted
        assert not any(req.method == "DELETE" for req in server.requests)
        assert client.delete(f"/api/publications/{pub_id}").status_code == 409

        # ---- Second publication: YouTube publishes at due time -> STATUS_SYNC confirms PUBLISHED.
        r = upload_publication(
            client, title="Programmée 2", privacy_status="private", publish_at=_iso(when)
        )
        pub2_id = r.json()["id"]
        assert client.post(
            f"/api/publications/{pub2_id}/queue", json={"mode": "schedule", "publish_at": _iso(when)}
        ).status_code == 200
        with SessionLocal() as db:
            run_worker(db)
        pub2 = client.get(f"/api/publications/{pub2_id}").json()
        assert pub2["status"] == "SCHEDULED"
        vid2 = pub2["youtube_video_id"]
        assert vid2 == "vid00000002"

        # Not due yet -> no STATUS_SYNC job yet.
        with SessionLocal() as db:
            assert worker.enqueue_due_scheduled(db) == 0

        # Simulate due date reached + YouTube switched the video to public.
        with SessionLocal() as db:
            p = db.get(Publication, pub2_id)
            p.publish_at = utcnow() - timedelta(minutes=1)
            db.commit()
            server.videos[vid2]["status"]["privacyStatus"] = "public"
            server.videos[vid2]["status"].pop("publishAt", None)
            assert worker.enqueue_due_scheduled(db) == 1
            # Enqueue is idempotent while a STATUS_SYNC job is pending.
            assert worker.enqueue_due_scheduled(db) == 0
            run_worker(db)

        pub2 = client.get(f"/api/publications/{pub2_id}").json()
        assert pub2["status"] == "PUBLISHED"
        assert pub2["privacy_status"] == "public"
        assert pub2["published_at"] is not None
        assert server.session_seq == 2


# --------------------------------------------------------------------------- thumbnails


def test_thumbnail_failure_never_fails_or_reuploads_video(real_env, real_client, monkeypatch):
    server = YouTubeMockServer()
    _install_mock(monkeypatch, server)
    with SessionLocal() as db:
        from .conftest import insert_channel

        insert_channel(db)

    with TestClient(app) as client:
        r = upload_publication(client, title="Miniature fragile", thumbnail=make_jpeg_bytes())
        pub_id = r.json()["id"]

        # retry-thumbnail on a draft without YouTube video -> conflict.
        assert client.post(f"/api/publications/{pub_id}/retry-thumbnail").status_code == 409
        assert client.post(f"/api/publications/{pub_id}/retry").status_code == 409

        server.fail_thumbnail_status = 400  # definitive refusal
        assert client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"}).status_code == 200
        with SessionLocal() as db:
            run_worker(db)

        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "PUBLISHED"  # video publication NOT failed
        assert pub["thumbnail_status"] == "FAILED"
        assert "refus" in (pub["thumbnail_error"] or "").lower() or pub["thumbnail_error"]
        assert pub["last_error"] is None
        assert pub["youtube_video_id"] == "vid00000001"
        assert server.session_seq == 1
        assert len(server.videos) == 1
        assert server.thumbnail_calls == []
        thumb_jobs = [j for j in pub["jobs"] if j["type"] == "THUMBNAIL"]
        assert thumb_jobs and thumb_jobs[-1]["status"] == "FAILED"
        # Local thumbnail file is kept for retry.
        assert pub["thumbnail_available"] is True

        # Retry ONLY the thumbnail: no new upload, no new video.
        r = client.post(f"/api/publications/{pub_id}/retry-thumbnail")
        assert r.status_code == 200, r.text
        assert r.json()["thumbnail_status"] == "PENDING"
        with SessionLocal() as db:
            run_worker(db)
        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["thumbnail_status"] == "SENT"
        assert pub["thumbnail_error"] is None
        assert pub["status"] == "PUBLISHED"
        assert server.session_seq == 1
        assert len(server.videos) == 1
        assert server.thumbnail_calls == ["vid00000001"]

        # Replacing the thumbnail on a published video sends it without touching the video.
        r = client.post(
            f"/api/publications/{pub_id}/thumbnail",
            files={"thumbnail": ("new.png", make_png_bytes(), "image/png")},
        )
        assert r.status_code == 200, r.text
        assert r.json()["thumbnail_status"] == "PENDING"
        with SessionLocal() as db:
            run_worker(db)
        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["thumbnail_status"] == "SENT"
        assert server.thumbnail_calls == ["vid00000001", "vid00000001"]
        assert len(list(storage.root().joinpath("thumbnails").glob("*"))) == 1
        assert server.session_seq == 1

        # Transient thumbnail failure is retried automatically (503), still no video re-upload.
        r = upload_publication(client, title="Miniature transitoire", thumbnail=make_png_bytes())
        pub2_id = r.json()["id"]
        server.fail_thumbnail_status = 503
        assert client.post(f"/api/publications/{pub2_id}/queue", json={"mode": "now"}).status_code == 200
        with SessionLocal() as db:
            run_worker(db)
        pub2 = client.get(f"/api/publications/{pub2_id}").json()
        assert pub2["status"] == "PUBLISHED"
        assert pub2["thumbnail_status"] == "SENT"
        assert server.session_seq == 2
        assert len(server.videos) == 2


# --------------------------------------------------------------------------- interruptions


def test_interruption_resume_and_server_restart_no_duplicate(real_env, real_client, monkeypatch):
    server = YouTubeMockServer()
    _install_mock(monkeypatch, server)
    with SessionLocal() as db:
        from .conftest import insert_channel

        insert_channel(db)

    with TestClient(app) as client:
        video = sample_video_bytes(620 * 1024)
        r = upload_publication(client, title="Reprise", video=video)
        pub_id = r.json()["id"]
        assert client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"}).status_code == 200

        # First chunk succeeds, second chunk hits a network interruption.
        server.fail_chunk_after_data = 262144
        server.fail_chunk_times = 1

        with SessionLocal() as db:
            assert worker.process_next_job(db, "w1") is True  # upload job -> chunk failure

        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "QUEUED"
        assert pub["upload_offset"] == 262144
        assert pub["upload_progress"] == int(262144 * 100 / len(video))
        assert pub["error_code"] == "network_error"
        assert "Connexion interrompue" in pub["last_error"]
        assert pub["next_attempt_at"] is not None
        assert pub["attempts"] == 1
        assert server.session_seq == 1
        assert len(server.videos) == 0
        # No immediate busy retry: exponential backoff scheduled (~15s).
        with SessionLocal() as db:
            job = db.execute(select(Job).where(Job.publication_id == pub_id, Job.type == "UPLOAD")).scalars().one()
            assert job.status == "PENDING"
            delay = (job.available_at.replace(tzinfo=timezone.utc) - utcnow()).total_seconds()
            assert 0 < delay <= 20

        with SessionLocal() as db:
            session_uri = db.get(Publication, pub_id).upload_session_uri
            assert session_uri and "/upload/session/sess1" in session_uri

        # Simulate a full server restart: drop engine/session caches, reopen from disk.
        reset_db_state()
        with SessionLocal() as db2:
            pub_row = db2.get(Publication, pub_id)
            assert pub_row.status == "QUEUED"
            assert pub_row.upload_session_uri == session_uri
            assert pub_row.upload_offset == 262144

            # Worker wakes up after backoff: it asks Google for the real offset and resumes.
            _advance_pending_jobs(db2)
            assert worker.process_next_job(db2, "w2") is True  # resumes upload to completion
            run_worker(db2)  # processing polls + thumbnail (no thumbnail configured)

        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "PUBLISHED"
        assert pub["upload_offset"] == len(video)
        assert pub["upload_progress"] == 100
        assert pub["thumbnail_status"] == "NONE"
        assert server.session_seq == 1  # same resumable session, never restarted from scratch
        assert len(server.videos) == 1
        sess = server.sessions["sess1"]
        assert bytes(sess["data"]) == video
        assert len(server.videos) == 1

        # Queue persistence across restart: create + queue, wipe DB engine caches, then worker runs.
        r = upload_publication(client, title="File persistante", video=sample_video_bytes(300 * 1024))
        pub2 = r.json()["id"]
        assert client.post(f"/api/publications/{pub2}/queue", json={"mode": "now"}).status_code == 200
        reset_db_state()
        with SessionLocal() as db3:
            got = db3.get(Publication, pub2)
            assert got.status == "QUEUED"
            run_worker(db3)
        pub2_data = client.get(f"/api/publications/{pub2}").json()
        assert pub2_data["status"] == "PUBLISHED"
        assert server.session_seq == 2

        # Crash recovery: job left RUNNING with an expired lease is recovered and processed.
        r = upload_publication(client, title="Bail expiré", video=sample_video_bytes(300 * 1024))
        pub3 = r.json()["id"]
        assert client.post(f"/api/publications/{pub3}/queue", json={"mode": "now"}).status_code == 200
        with SessionLocal() as db4:
            job = db4.execute(select(Job).where(Job.publication_id == pub3, Job.type == "UPLOAD")).scalars().one()
            job.status = "RUNNING"
            job.lease_owner = "dead-worker"
            job.lease_until = utcnow() - timedelta(minutes=1)
            db4.commit()
            assert worker.recover_expired_leases(db4) == 1
            job = db4.get(Job, job.id)
            assert job.status == "PENDING" and job.lease_owner is None
            run_worker(db4)
        assert client.get(f"/api/publications/{pub3}").json()["status"] == "PUBLISHED"


def test_lost_final_response_never_creates_duplicate_video(real_env, real_client, monkeypatch):
    server = YouTubeMockServer()
    _install_mock(monkeypatch, server)
    with SessionLocal() as db:
        from .conftest import insert_channel

        insert_channel(db)

    with TestClient(app) as client:
        r = upload_publication(client, title="Réponse perdue", video=sample_video_bytes(600 * 1024))
        pub_id = r.json()["id"]
        assert client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"}).status_code == 200

        # The mock finalizes the video but the HTTP response is lost (network error).
        server.lose_final_response = True
        with SessionLocal() as db:
            assert worker.process_next_job(db, "w1") is True

        # On Google's side a video exists, but the job has not recorded it yet.
        assert len(server.videos) == 1
        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "QUEUED"
        assert pub["youtube_video_id"] is None
        assert pub["upload_offset"] == 524288  # last acknowledged chunk

        # Retry must query the existing resumable session instead of inserting a new video.
        with SessionLocal() as db:
            run_worker(db)

        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "PUBLISHED"
        assert pub["youtube_video_id"] == "vid00000001"
        assert server.session_seq == 1  # only one videos.insert session ever created
        assert len(server.videos) == 1
        assert server.videos["vid00000001"]["snippet"]["title"] == "Réponse perdue"


def test_non_retryable_failure_then_manual_retry(real_env, real_client, monkeypatch):
    server = YouTubeMockServer()
    _install_mock(monkeypatch, server)
    with SessionLocal() as db:
        from .conftest import insert_channel

        insert_channel(db)

    with TestClient(app) as client:
        r = upload_publication(client, title="Refus définitif", video=sample_video_bytes(300 * 1024))
        pub_id = r.json()["id"]
        assert client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"}).status_code == 200

        server.fail_initiate_status = 400
        with SessionLocal() as db:
            run_worker(db, advance=False)

        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "FAILED"
        assert pub["error_code"] == "invalid_request"
        assert "Requête refusée" in pub["last_error"]
        assert pub["attempts"] == 1
        assert pub["next_attempt_at"] is None
        assert server.videos == {}
        assert len(list(storage.root().joinpath("videos").glob("*"))) == 1  # kept for retry

        # No automatic retry loop for definitive refusals.
        with SessionLocal() as db:
            assert worker.process_next_job(db, "test") is False

        # Manual retry -> works, source cleaned after success.
        r = client.post(f"/api/publications/{pub_id}/retry")
        assert r.status_code == 200 and r.json()["status"] == "QUEUED", r.text
        with SessionLocal() as db:
            run_worker(db)
        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "PUBLISHED"
        assert pub["last_error"] is None
        assert len(server.videos) == 1
        assert list(storage.root().joinpath("videos").glob("*")) == []

        # Cancel a FAILED publication (new upload refused again) -> CANCELLED, source deleted locally.
        r = upload_publication(client, title="À annuler", video=sample_video_bytes(300 * 1024))
        pub2 = r.json()["id"]
        assert client.post(f"/api/publications/{pub2}/queue", json={"mode": "now"}).status_code == 200
        server.fail_initiate_status = 403
        with SessionLocal() as db:
            run_worker(db, advance=False)
        assert client.get(f"/api/publications/{pub2}").json()["status"] == "FAILED"
        r = client.post(f"/api/publications/{pub2}/cancel")
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
        assert client.delete(f"/api/publications/{pub2}").status_code == 200
        assert client.get(f"/api/publications/{pub2}").status_code == 404


def test_quota_exceeded_waits_for_reset_without_failing(real_env, real_client, monkeypatch):
    server = YouTubeMockServer()
    _install_mock(monkeypatch, server)
    with SessionLocal() as db:
        from .conftest import insert_channel

        insert_channel(db)

    with TestClient(app) as client:
        r = upload_publication(client, title="Quota", video=sample_video_bytes(300 * 1024))
        pub_id = r.json()["id"]
        assert client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"}).status_code == 200

        server.quota_403_once = True
        with SessionLocal() as db:
            assert worker.process_next_job(db, "w1") is True

        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "QUEUED"  # not FAILED: transient/quota error
        assert pub["error_code"] == "quota_exceeded"
        assert "Quota" in pub["last_error"]
        assert pub["next_attempt_at"] is not None
        # Retry is deferred (quota resets at Pacific midnight), not a busy loop.
        with SessionLocal() as db:
            job = db.execute(select(Job).where(Job.publication_id == pub_id)).scalars().one()
            assert job.status == "PENDING"
            delay = (job.available_at.replace(tzinfo=timezone.utc) - utcnow()).total_seconds()
            assert delay >= 55
        q = client.get("/api/quota").json()
        assert q["uploads_used"] == 0
        assert q["units_used"] == 0
        assert q["quota_errors"] and q["quota_errors"][0]["method"] == "videos.insert"

        # Once available again (simulated), the upload proceeds.
        with SessionLocal() as db:
            run_worker(db)
        assert client.get(f"/api/publications/{pub_id}").json()["status"] == "PUBLISHED"
        assert server.session_seq == 1
        assert len(server.videos) == 1


# --------------------------------------------------------------------------- simulation


def test_simulation_mode_end_to_end(app_env):
    with TestClient(app) as client:
        # Connect (simulated) channel explicitly.
        r = client.get("/api/auth/google/login")
        assert r.status_code == 200 and r.json()["simulation"] is True
        channel = client.get("/api/settings").json()["channel"]
        assert channel["is_simulation"] is True

        r = upload_publication(
            client,
            title="Vidéo simulation",
            tags="sim, test",
            privacy_status="public",
            thumbnail=make_jpeg_bytes(),
        )
        assert r.status_code == 201, r.text
        pub = r.json()
        pub_id = pub["id"]
        assert pub["is_simulation"] is True
        assert pub["status"] == "DRAFT"

        r = client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"})
        assert r.status_code == 200, r.text
        with SessionLocal() as db:
            run_worker(db)
        pub = client.get(f"/api/publications/{pub_id}").json()
        assert pub["status"] == "PUBLISHED", pub
        assert pub["youtube_video_id"].startswith("sim")
        assert pub["youtube_url"].startswith("simulation://")
        assert pub["is_simulation"] is True
        assert pub["thumbnail_status"] == "SENT"
        assert pub["source_cleaned"] is True
        # Simulated API calls do not consume real quota estimate.
        assert client.get("/api/quota").json()["units_used"] == 0
        assert client.get("/api/dashboard").json()["counts"]["PUBLISHED"] == 1

        # Simulated scheduled flow.
        when = (utcnow() + timedelta(hours=2)).replace(microsecond=0)
        r = upload_publication(client, title="Simulation programmée", publish_at=_iso(when))
        sim2 = r.json()["id"]
        assert client.post(
            f"/api/publications/{sim2}/queue", json={"mode": "schedule", "publish_at": _iso(when)}
        ).status_code == 200
        with SessionLocal() as db:
            run_worker(db)
        pub2 = client.get(f"/api/publications/{sim2}").json()
        assert pub2["status"] == "SCHEDULED"
        assert pub2["privacy_status"] == "private"
        assert pub2["youtube_privacy_status"] == "private"
        assert pub2["is_simulation"] is True
        # Simulated YouTube publishing at due time.
        from app.youtube_api import force_simulated_publish_due

        force_simulated_publish_due(pub2["youtube_video_id"])
        with SessionLocal() as db:
            p = db.get(Publication, sim2)
            p.publish_at = utcnow() - timedelta(minutes=1)
            db.commit()
            assert worker.enqueue_due_scheduled(db) == 1
            run_worker(db)
        assert client.get(f"/api/publications/{sim2}").json()["status"] == "PUBLISHED"


# --------------------------------------------------------------------------- CSV import


def test_csv_import_creates_history_without_duplicates(real_env, real_client):
    csv_content = (
        "Title,Description,Tags,YouTube URL,Published At\n"
        'Old Short,Old description,#robots #fun,https://www.youtube.com/shorts/dQw4w9WgXcQ,2026-01-02T10:00:00Z\n'
        'Draft idea,Draft description,"a, b",,\n'
        ',,,, \n'
    ).encode("utf-8")
    with TestClient(app) as client:
        r = client.post(
            "/api/import/buffer-csv",
            files={"file": ("buffer_export.csv", csv_content, "text/csv")},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {"imported": 2, "skipped": 1}
        items = client.get("/api/publications").json()["items"]
        by_title = {p["title"]: p for p in items}
        old = by_title["Old Short"]
        assert old["status"] == "PUBLISHED"
        assert old["youtube_video_id"] == "dQw4w9WgXcQ"
        assert old["youtube_url"].endswith("/shorts/dQw4w9WgXcQ")
        assert old["tags"] == ["robots", "fun"]
        assert old["source"] == "buffer_csv"
        assert old["published_at"] == "2026-01-02T10:00:00Z"
        # Imported videos are never deleted/retried against YouTube automatically.
        assert by_title["Draft idea"]["status"] == "DRAFT"
        assert old["video_available"] is False
        assert client.delete(f"/api/publications/{old['id']}").status_code == 409

        # Re-import is idempotent (no duplicates).
        r = client.post(
            "/api/import/buffer-csv",
            files={"file": ("buffer_export.csv", csv_content, "text/csv")},
        )
        assert r.json() == {"imported": 0, "skipped": 3}
        assert len(client.get("/api/publications").json()["items"]) == 2

        # Invalid CSV -> clear error.
        r = client.post(
            "/api/import/buffer-csv",
            files={"file": ("bad.csv", b"foo,bar\n1,2\n", "text/csv")},
        )
        assert r.status_code == 400 and r.json()["code"] == "invalid_csv"
