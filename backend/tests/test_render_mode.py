"""Single-service mode used for card-free hosting (Render + Neon):

- FastAPI serves the static Next.js export (SERVE_STATIC_DIR) on the same origin as /api.
- The job worker runs inside the API process (EMBED_WORKER=true) with the same queue/heartbeat.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import reset_settings_cache
from app.main import app

from .conftest import make_png_bytes, upload_publication


def _make_static_export(base: Path) -> Path:
    out = base / "static_out"
    (out / "_next" / "static" / "chunks").mkdir(parents=True)
    (out / "_next" / "static" / "chunks" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (out / "index.html").write_text("<!doctype html><html><body>ACCUEIL</body></html>", encoding="utf-8")
    (out / "calendar.html").write_text("<!doctype html><html><body>CALENDRIER</body></html>", encoding="utf-8")
    (out / "publications.html").write_text("<!doctype html><html><body>PUBLICATIONS</body></html>", encoding="utf-8")
    (out / "404.html").write_text("<!doctype html><html><body>INTROUVABLE</body></html>", encoding="utf-8")
    return out


def _enable_render_mode(monkeypatch, out_dir: Path) -> None:
    monkeypatch.setenv("SERVE_STATIC_DIR", str(out_dir))
    monkeypatch.setenv("EMBED_WORKER", "true")
    monkeypatch.setenv("WORKER_POLL_SECONDS", "0.1")
    monkeypatch.setenv("WORKER_HEARTBEAT_SECONDS", "1")
    reset_settings_cache()


def test_static_export_served_with_api_on_same_origin(app_env, monkeypatch):
    out = _make_static_export(app_env)
    _enable_render_mode(monkeypatch, out)

    with TestClient(app) as client:
        r = client.get("/")
        assert r.status_code == 200 and "ACCUEIL" in r.text
        assert r.headers["content-type"].startswith("text/html")
        assert "no-cache" in r.headers.get("cache-control", "")

        # Clean URLs from the Next export (/calendar.html served for /calendar and /calendar/).
        for path in ("/calendar", "/calendar/", "/publications"):
            r = client.get(path)
            assert r.status_code == 200, (path, r.status_code)
        assert "CALENDRIER" in client.get("/calendar").text
        assert "PUBLICATIONS" in client.get("/publications?tab=drafts").text

        # Hashed Next assets: served with long-lived immutable cache.
        r = client.get("/_next/static/chunks/app.js")
        assert r.status_code == 200 and "console.log('ok');" in r.text
        assert "immutable" in r.headers.get("cache-control", "")

        # Unknown page -> exported 404.html; unknown API route -> JSON error (never the SPA HTML).
        r = client.get("/page-qui-nexiste-pas")
        assert r.status_code == 404 and "INTROUVABLE" in r.text
        r = client.get("/api/route-inconnue")
        assert r.status_code == 404
        assert r.json()["code"] == "http_error"
        assert "INTROUVABLE" not in r.text

        # Real API still works on the same origin.
        assert client.get("/api/health").json()["status"] == "ok"
        assert client.get("/api/health").json()["db"] is True
        assert client.get("/api/auth/session").status_code == 200

        # Path traversal never escapes the export directory.
        r = client.get("/..%2f..%2fbackend%2fapp%2fconfig.py")
        assert r.status_code == 404
        assert "DEFAULT_SCOPES" not in r.text


def test_embedded_worker_processes_publication_and_stops_cleanly(app_env, monkeypatch):
    out = _make_static_export(app_env)
    _enable_render_mode(monkeypatch, out)

    with TestClient(app) as client:
        # Worker heartbeat comes from the in-process thread (no separate worker process).
        deadline = time.time() + 10
        health = {}
        while time.time() < deadline:
            health = client.get("/api/health").json()
            if health.get("worker_alive"):
                break
            time.sleep(0.2)
        assert health.get("worker_alive") is True, health
        assert any(t.name == "towntube-worker" and t.is_alive() for t in threading.enumerate())

        # Simulated OAuth + upload + queue immediately.
        assert client.get("/api/auth/google/login").status_code == 200
        r = upload_publication(
            client,
            title="Render mode embarqué",
            thumbnail=make_png_bytes(),
            privacy_status="private",
        )
        assert r.status_code == 201, r.text
        pub_id = r.json()["id"]
        assert client.post(f"/api/publications/{pub_id}/queue", json={"mode": "now"}).status_code == 200

        deadline = time.time() + 20
        pub = {}
        while time.time() < deadline:
            pub = client.get(f"/api/publications/{pub_id}").json()
            if pub["status"] == "PUBLISHED" and pub["thumbnail_status"] == "SENT":
                break
            time.sleep(0.2)
        assert pub.get("status") == "PUBLISHED", pub
        assert pub["youtube_video_id"].startswith("sim")
        assert pub["thumbnail_status"] == "SENT"
        assert pub["source_cleaned"] is True
        assert pub["video_available"] is False
        jobs = {j["type"]: j["status"] for j in pub["jobs"]}
        assert jobs.get("UPLOAD") == "DONE" and jobs.get("PROCESS") == "DONE" and jobs.get("THUMBNAIL") == "DONE", jobs

    # Leaving the TestClient context stops the embedded worker thread.
    deadline = time.time() + 10
    while time.time() < deadline and any(t.name == "towntube-worker" and t.is_alive() for t in threading.enumerate()):
        time.sleep(0.1)
    assert not any(t.name == "towntube-worker" and t.is_alive() for t in threading.enumerate())
