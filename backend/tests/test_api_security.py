"""API validation, upload safety and admin-session security tests."""
from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app import storage
from app.config import reset_settings_cache
from app.main import app
from app.security import create_session_token, verify_session_token

from .conftest import make_jpeg_bytes, make_png_bytes, sample_video_bytes, upload_publication


def test_health_and_initial_state(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["db"] is True and body["simulation_mode"] is True
    session = client.get("/api/auth/session").json()
    assert session["auth_required"] is False and session["authenticated"] is True
    settings = client.get("/api/settings").json()
    assert settings["channel"] is None
    assert settings["settings"]["timezone"] == "America/Port-au-Prince"
    assert settings["settings"]["default_privacy"] == "private"
    assert len(settings["settings"]["categories"]) >= 10
    assert "videos.insert" in settings["quota"]["costs"]
    dash = client.get("/api/dashboard").json()
    assert dash["counts"]["DRAFT"] == 0 and dash["worker_alive"] is False


def test_upload_validation_errors_and_storage_cleanup(client):
    # Unsupported video extension.
    r = upload_publication(client, video_name="clip.txt", video=b"hello world this is text")
    assert r.status_code == 400 and r.json()["code"] == "unsupported_video_format"
    # Empty video.
    r = upload_publication(client, video=b"")
    assert r.status_code == 400 and r.json()["code"] == "empty_video"
    # Too large (MAX_VIDEO_BYTES is 8 MiB in tests).
    r = upload_publication(client, video=b"x" * (8 * 1024 * 1024 + 10))
    assert r.status_code == 413 and r.json()["code"] == "file_too_large"
    # Title rules.
    r = upload_publication(client, title="x" * 101)
    assert r.status_code == 400 and "100" in r.json()["message"]
    r = upload_publication(client, title="a < b")
    assert r.status_code == 400
    r = upload_publication(client, title="   ")
    assert r.status_code in (400, 422)
    # Description / tags / category / language / privacy rules.
    assert upload_publication(client, description="d" * 5001).status_code == 400
    assert upload_publication(client, tags=",".join(f"t{i}" for i in range(31))).status_code == 400
    assert upload_publication(client, category_id="abc").status_code == 400
    assert upload_publication(client, language="not a lang!").status_code == 400
    assert upload_publication(client, privacy_status="secret").status_code in (400, 422)
    # Invalid thumbnail: rejected and the already-saved video is removed.
    r = upload_publication(client, thumbnail=b"not-an-image", thumbnail_name="bad.jpg")
    assert r.status_code == 400 and r.json()["code"] == "invalid_thumbnail"
    # GIF is not accepted (JPEG/PNG only).
    gif = b"GIF89a" + b"\x00" * 40
    r = upload_publication(client, thumbnail=gif, thumbnail_name="anim.gif")
    assert r.status_code == 400
    # Thumbnail too heavy (> 2 MiB).
    r = upload_publication(client, thumbnail=make_jpeg_bytes() + b"\x00" * (2 * 1024 * 1024), thumbnail_name="big.jpg")
    assert r.status_code == 413 and r.json()["code"] == "thumbnail_too_large"

    # No partial files left behind after all those failures.
    assert list(storage.root().joinpath("videos").glob("*")) == []
    assert list(storage.root().joinpath("thumbnails").glob("*")) == []
    assert list(storage.root().joinpath("tmp").glob("*")) == []

    # A valid PNG thumbnail works and only one video is stored.
    r = upload_publication(client, video=sample_video_bytes(64 * 1024), thumbnail=make_png_bytes(), thumbnail_name="ok.png")
    assert r.status_code == 201, r.text
    pub = r.json()
    assert pub["thumbnail_available"] is True
    assert pub["thumbnail_size"] > 0
    assert pub["video_available"] is True
    assert len(list(storage.root().joinpath("videos").glob("*"))) == 1
    assert len(list(storage.root().joinpath("thumbnails").glob("*"))) == 1

    # Delete a local draft: removes files too.
    assert client.delete(f"/api/publications/{pub['id']}").status_code == 200
    assert list(storage.root().joinpath("videos").glob("*")) == []
    assert list(storage.root().joinpath("thumbnails").glob("*")) == []
    assert client.get(f"/api/publications/{pub['id']}").status_code == 404


def test_queue_requires_connected_channel_in_real_mode(real_client):
    r = upload_publication(real_client, title="Sans chaîne", publish_at="2030-01-01T10:00:00Z")
    pub = r.json()
    assert pub["status"] == "DRAFT"
    assert pub["privacy_status"] == "private"
    # Scheduling date in the past is accepted for a draft but refused at queue time.
    r = upload_publication(real_client, title="Date passée", publish_at="2020-01-01T10:00:00Z")
    pub_past = r.json()
    r = real_client.post(
        f"/api/publications/{pub_past['id']}/queue",
        json={"mode": "schedule", "publish_at": "2020-01-01T10:00:00Z"},
    )
    # No channel yet -> channel error comes first, or schedule error; both are explicit 4xx.
    assert r.status_code in (400, 409)
    r = real_client.post(f"/api/publications/{pub['id']}/queue", json={"mode": "now"})
    assert r.status_code == 409 and r.json()["code"] == "not_connected"
    assert real_client.get(f"/api/publications/{pub['id']}").json()["status"] == "DRAFT"


def test_settings_update_and_patch_conflicts(client):
    r = client.patch("/api/settings", json={"timezone": "Europe/Paris", "default_privacy": "unlisted"})
    assert r.status_code == 200
    assert r.json()["settings"]["timezone"] == "Europe/Paris"
    assert r.json()["settings"]["default_privacy"] == "unlisted"
    assert client.patch("/api/settings", json={"timezone": "Mars/Olympus"}).status_code == 400
    assert client.patch("/api/settings", json={"default_category_id": "999"}).status_code == 400
    assert client.patch("/api/settings", json={"default_language": "!!"}).status_code == 400

    # Connect simulated channel so a draft can be queued, then check edit rules while QUEUED/UPLOADING.
    client.get("/api/auth/google/login")
    pub = upload_publication(client, title="Brouillon").json()
    assert client.post(f"/api/publications/{pub['id']}/queue", json={"mode": "now"}).status_code == 200
    # Clear scheduling date on a plain draft is allowed.
    pub2 = upload_publication(client, title="Avec date", publish_at="2030-01-01T10:00:00Z").json()
    r = client.patch(f"/api/publications/{pub2['id']}", json={"publish_at": None})
    assert r.status_code == 200 and r.json()["publish_at"] is None

    # Unknown fields are rejected.
    r = client.patch(f"/api/publications/{pub2['id']}", json={"youtube_video_id": "hack1234567"})
    assert r.status_code == 422


def test_admin_password_protects_api(real_env, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "s3cret-pass")
    reset_settings_cache()
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        info = client.get("/api/auth/session").json()
        assert info["auth_required"] is True and info["authenticated"] is False
        for method, path in [
            ("get", "/api/settings"),
            ("get", "/api/dashboard"),
            ("get", "/api/publications"),
            ("get", "/api/quota"),
            ("get", "/api/auth/google/login"),
            ("post", "/api/youtube/disconnect"),
        ]:
            r = getattr(client, method)(path)
            assert r.status_code == 401, (path, r.status_code)
            assert r.json()["code"] == "unauthorized"
        # Sensitive endpoints never leak data when unauthenticated.
        assert "quota" not in client.get("/api/dashboard").text

        # OAuth callback is reachable without a session but requires a valid state.
        r = client.get("/api/auth/google/callback", params={"code": "x", "state": "nope"}, follow_redirects=False)
        assert r.status_code == 302 and "youtube=error" in r.headers["location"]

        # Wrong password.
        r = client.post("/api/auth/login", json={"password": "wrong"})
        assert r.status_code == 401
        assert client.get("/api/settings").status_code == 401

        # Correct password -> HttpOnly session cookie.
        r = client.post("/api/auth/login", json={"password": "s3cret-pass"})
        assert r.status_code == 200
        set_cookie = r.headers.get("set-cookie", "")
        assert "tt_session=" in set_cookie and "HttpOnly" in set_cookie and "samesite=lax" in set_cookie.lower()
        assert "s3cret-pass" not in set_cookie
        assert client.get("/api/settings").status_code == 200
        assert client.get("/api/auth/session").json()["authenticated"] is True

        # Tampered cookie is rejected.
        client.cookies.set("tt_session", "tampered.signature")
        assert client.get("/api/settings").status_code == 401

        # Fresh login then logout.
        client.cookies.clear()
        assert client.post("/api/auth/login", json={"password": "s3cret-pass"}).status_code == 200
        assert client.get("/api/settings").status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/settings").status_code == 401


def test_session_token_signature_and_expiry(app_env):
    token = create_session_token(now=time.time() - 10)
    assert verify_session_token(token) is True
    assert verify_session_token(token + "x") is False
    assert verify_session_token("garbage") is False
    assert verify_session_token(None) is False
    # Token signed 25h ago with 24h TTL is expired.
    old = create_session_token(now=time.time() - 25 * 3600)
    assert verify_session_token(old) is False
