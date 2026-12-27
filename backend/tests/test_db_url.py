"""DATABASE_URL normalization (SQLite paths + Neon/libpq PostgreSQL URLs with psycopg 3)."""
from __future__ import annotations

from app.config import HUB_ROOT
from app.db import normalize_database_url


def test_plain_postgresql_url_uses_psycopg_driver():
    # Neon CLI (`neon init`, `neon env pull`) and Render write libpq-style URLs.
    raw = "postgresql://neondb_owner:secret@ep-example-pooler.us-east-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    assert normalize_database_url(raw) == raw.replace("postgresql://", "postgresql+psycopg://", 1)


def test_postgres_scheme_alias_uses_psycopg_driver():
    assert (
        normalize_database_url("postgres://u:p@host:5432/db")
        == "postgresql+psycopg://u:p@host:5432/db"
    )


def test_explicit_psycopg_url_is_unchanged():
    url = "postgresql+psycopg://u:p@host/db?sslmode=require"
    assert normalize_database_url(url) == url


def test_relative_sqlite_path_is_resolved_from_hub_root():
    out = normalize_database_url("sqlite:///./youtube_hub.db")
    assert out == "sqlite:///" + (HUB_ROOT / "youtube_hub.db").resolve().as_posix()


def test_absolute_sqlite_and_memory_urls_are_unchanged():
    for url in ("sqlite:////tmp/towntube.db", "sqlite:///:memory:", "sqlite://"):
        assert normalize_database_url(url) == url
