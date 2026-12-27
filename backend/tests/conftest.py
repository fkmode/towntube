from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest

# Make `app` importable when pytest is launched from the backend folder.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _set_base_env(monkeypatch, tmp_path: Path, *, simulation: bool, admin_password: str = "") -> str:
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    db_path = (tmp_path / "test.db").as_posix()
    env = {
        "APP_ENV": "test",
        "APP_BASE_URL": "http://localhost:3000",
        "DATABASE_URL": f"sqlite:///{db_path}",
        "STORAGE_PATH": str(tmp_path / "storage"),
        "TOKEN_ENCRYPTION_KEY": key,
        "GOOGLE_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
        "GOOGLE_CLIENT_SECRET": "test-client-secret",
        "GOOGLE_REDIRECT_URI": "http://localhost:3000/api/auth/google/callback",
        "GOOGLE_OAUTH_SCOPES": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.force-ssl",
        "SIMULATION_MODE": "true" if simulation else "false",
        "ADMIN_PASSWORD": admin_password,
        "CORS_ORIGINS": "",
        "CLEANUP_SOURCE_AFTER_UPLOAD": "true",
        "UPLOAD_CHUNK_SIZE": "262144",
        "MAX_VIDEO_BYTES": str(8 * 1024 * 1024),
        "MAX_THUMBNAIL_BYTES": str(2 * 1024 * 1024),
        "DAILY_QUOTA_UNITS": "10000",
        "DAILY_UPLOAD_LIMIT": "100",
        "SESSION_TTL_HOURS": "24",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return key


def _reset_caches() -> None:
    from app.config import reset_settings_cache
    from app.db import reset_db_state
    from app import youtube_api

    reset_settings_cache()
    reset_db_state()
    youtube_api.set_client_factory(None)


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    """Fresh settings, SQLite DB and storage directory for each test."""
    _set_base_env(monkeypatch, tmp_path, simulation=True)
    _reset_caches()
    from app.db import init_db

    init_db()
    yield tmp_path
    _reset_caches()


@pytest.fixture
def real_env(app_env, monkeypatch):
    """Real-mode code path (no SimulatedYouTubeClient), HTTP mocked in tests."""
    monkeypatch.setenv("SIMULATION_MODE", "false")
    from app.config import reset_settings_cache

    reset_settings_cache()
    return app_env


@pytest.fixture
def db(app_env):
    from app.db import SessionLocal

    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def client(app_env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def real_client(real_env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


# --------------------------------------------------------------------------- helpers

def sample_video_bytes(size: int = 600 * 1024) -> bytes:
    """Deterministic fake video payload (never sent anywhere real in tests)."""
    pattern = bytes(range(256))
    body = (pattern * (size // len(pattern) + 1))[:size]
    return b"\x00\x00\x00\x18ftypmp42" + body[12:]


def make_jpeg_bytes(color=(200, 30, 60), size=(128, 72)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


def make_png_bytes(color=(20, 120, 220), size=(64, 64)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def upload_publication(
    client,
    *,
    title: str = "Ma vidéo test",
    description: str = "Description de test",
    tags: str = "robots, test",
    category_id: str = "24",
    language: str = "en",
    privacy_status: str = "private",
    publish_at: str | None = None,
    video: bytes | None = None,
    video_name: str = "clip.mp4",
    thumbnail: bytes | None = None,
    thumbnail_name: str = "thumb.jpg",
    client_token: str | None = None,
    extra: dict | None = None,
):
    data = {
        "title": title,
        "description": description,
        "tags": tags,
        "category_id": category_id,
        "language": language,
        "privacy_status": privacy_status,
    }
    if publish_at is not None:
        data["publish_at"] = publish_at
    if client_token:
        data["client_token"] = client_token
    if extra:
        data.update(extra)
    files = {"video": (video_name, video if video is not None else sample_video_bytes(), "video/mp4")}
    if thumbnail is not None:
        files["thumbnail"] = (thumbnail_name, thumbnail, "image/jpeg")
    return client.post("/api/publications", data=data, files=files)


def insert_channel(db, *, channel_id: str = "UC_TEST_CHANNEL_1", title: str = "Chaîne de test"):
    from datetime import timedelta

    from app.models import Channel, utcnow
    from app.security import encrypt_secret

    ch = Channel(
        channel_id=channel_id,
        title=title,
        thumbnail_url=None,
        access_token_enc=encrypt_secret("test-access-token"),
        refresh_token_enc=encrypt_secret("test-refresh-token"),
        token_expires_at=utcnow() + timedelta(hours=1),
        scopes="https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.force-ssl",
        status="connected",
        is_simulation=False,
    )
    db.add(ch)
    db.commit()
    db.refresh(ch)
    return ch
