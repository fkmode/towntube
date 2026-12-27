"""OAuth 2.0 tests: state CSRF, channel identification, encrypted tokens, refresh, disconnect."""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app import services
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import Channel, OAuthState, utcnow
from app.security import decrypt_secret, encrypt_secret
from app.youtube_api import YouTubeClient, YouTubeError, set_client_factory

from .test_youtube_client import YouTubeMockServer


class FakeOAuth:
    instances: list["FakeOAuth"] = []
    next_refresh_error: YouTubeError | None = None

    def __init__(self) -> None:
        self.refresh_token = "test-refresh-token"
        self.access_token = "test-access-token"
        self.refresh_error: YouTubeError | None = None
        self.exchange_error: YouTubeError | None = None
        self.revoked: list[str] = []
        self.authorize_calls: list[dict] = []
        self.exchange_calls: list[dict] = []
        FakeOAuth.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self) -> None:
        pass

    def authorize_url(self, state, *, client_id, redirect_uri, scopes):
        self.authorize_calls.append(
            {"state": state, "client_id": client_id, "redirect_uri": redirect_uri, "scopes": scopes}
        )
        return (
            "https://accounts.google.com/o/oauth2/v2/auth?"
            f"client_id={client_id}&redirect_uri={redirect_uri}&response_type=code"
            f"&scope={scopes.replace(' ', '+')}&access_type=offline&prompt=consent&state={state}"
        )

    def exchange_code(self, code, *, client_id, client_secret, redirect_uri):
        self.exchange_calls.append(
            {"code": code, "client_id": client_id, "client_secret": client_secret, "redirect_uri": redirect_uri}
        )
        if self.exchange_error:
            raise self.exchange_error
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_in": 3600,
            "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.force-ssl",
            "token_type": "Bearer",
        }

    def refresh(self, refresh_token, *, client_id, client_secret):
        if self.refresh_error:
            raise self.refresh_error
        if FakeOAuth.next_refresh_error:
            raise FakeOAuth.next_refresh_error
        return {"access_token": "fresh-access-token", "expires_in": 3600}

    def revoke(self, token):
        self.revoked.append(token)


@pytest.fixture
def fake_oauth(real_env, monkeypatch):
    FakeOAuth.instances.clear()
    FakeOAuth.next_refresh_error = None
    monkeypatch.setattr(services, "GoogleOAuth", lambda: FakeOAuth())
    return FakeOAuth


def _state_from_url(url: str) -> str:
    return parse_qs(urlparse(url).query)["state"][0]


def test_simulation_oauth_creates_flagged_channel(app_env):
    with TestClient(app) as client:
        r = client.get("/api/auth/google/login")
        assert r.status_code == 200
        body = r.json()
        assert body["simulation"] is True
        assert body["authorize_url"].endswith("/settings?youtube=connected&simulation=1")
        with SessionLocal() as s:
            ch = services.get_channel(s)
            assert ch is not None and ch.is_simulation is True
            assert ch.channel_id == "UC_SIMULATION_DEMO"
        info = client.get("/api/settings").json()
        assert info["settings"]["simulation_mode"] is True
        assert info["channel"]["is_simulation"] is True
        assert info["channel"]["title"].startswith("Chaîne de démonstration")
        # Disconnect works in simulation without network calls.
        assert client.post("/api/youtube/disconnect").status_code == 200
        assert client.get("/api/settings").json()["channel"] is None


def test_oauth_state_validation_and_channel_identification(fake_oauth):
    server = YouTubeMockServer()
    set_client_factory(lambda: YouTubeClient(transport=httpx.MockTransport(server.handler)))
    with TestClient(app) as client:
        settings = get_settings()
        r = client.get("/api/auth/google/login")
        assert r.status_code == 200
        login = r.json()
        assert login["simulation"] is False
        url = login["authorize_url"]
        q = parse_qs(urlparse(url).query)
        assert q["access_type"] == ["offline"]
        assert q["prompt"] == ["consent"]
        state = q["state"][0]
        assert fake_oauth.instances[-1].authorize_calls[-1]["redirect_uri"] == settings.google_redirect_uri
        assert "youtube.upload" in fake_oauth.instances[-1].authorize_calls[-1]["scopes"]
        assert "youtube.force-ssl" in fake_oauth.instances[-1].authorize_calls[-1]["scopes"]

        # 1) Unknown state -> rejected, no channel created.
        r = client.get("/api/auth/google/callback", params={"code": "abc", "state": "forged"}, follow_redirects=False)
        assert r.status_code == 302
        assert "youtube=error" in r.headers["location"]
        assert "inconnu" in r.headers["location"] or "utilis" in r.headers["location"]
        with SessionLocal() as s:
            assert services.get_channel(s) is None

        # 2) User denied consent -> Google error forwarded, state not consumed.
        r = client.get("/api/auth/google/callback", params={"error": "access_denied", "state": state}, follow_redirects=False)
        assert r.status_code == 302
        assert "youtube=error" in r.headers["location"]
        with SessionLocal() as s:
            row = s.get(OAuthState, state)
            assert row is not None and row.consumed is False

        # 3) Valid callback -> token exchange + channel identification.
        r = client.get("/api/auth/google/callback", params={"code": "auth-code-1", "state": state}, follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"] == "http://localhost:3000/settings?youtube=connected"
        assert fake_oauth.instances[-1].exchange_calls[-1]["code"] == "auth-code-1"
        assert fake_oauth.instances[-1].exchange_calls[-1]["redirect_uri"] == settings.google_redirect_uri

        with SessionLocal() as s:
            ch = services.get_channel(s)
            assert ch is not None
            assert ch.channel_id == "UC_REAL_123"
            assert ch.title == "Ma vraie chaîne"
            assert ch.is_simulation is False
            assert ch.status == "connected"
            # Tokens are encrypted at rest (never plaintext).
            assert "test-access-token" not in ch.access_token_enc
            assert "test-refresh-token" not in ch.refresh_token_enc
            assert decrypt_secret(ch.access_token_enc) == "test-access-token"
            assert decrypt_secret(ch.refresh_token_enc) == "test-refresh-token"
            # channels.list cost tracked.
            state_row = s.get(OAuthState, state)
            assert state_row.consumed is True

        info = client.get("/api/settings")
        assert info.status_code == 200
        text = info.text
        assert "test-access-token" not in text
        assert "test-refresh-token" not in text
        assert "ia29" not in text and "ya29" not in text
        data = info.json()
        assert data["channel"]["channel_id"] == "UC_REAL_123"
        assert data["channel"]["title"] == "Ma vraie chaîne"
        assert not any(k in data["channel"] for k in ("access_token", "refresh_token", "access_token_enc", "refresh_token_enc"))
        assert data["quota"]["units_used"] == 1
        assert data["quota"]["by_method"]["channels.list"]["calls"] == 1

        # 4) Replay of the same state -> rejected (single-use).
        r = client.get("/api/auth/google/callback", params={"code": "auth-code-1", "state": state}, follow_redirects=False)
        assert r.status_code == 302
        assert "youtube=error" in r.headers["location"]


def test_oauth_expired_state_rejected(fake_oauth):
    with TestClient(app) as client:
        login = client.get("/api/auth/google/login").json()
        state = _state_from_url(login["authorize_url"])
        with SessionLocal() as s:
            row = s.get(OAuthState, state)
            row.expires_at = utcnow() - timedelta(minutes=1)
            s.commit()
        r = client.get("/api/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False)
        assert r.status_code == 302
        assert "youtube=error" in r.headers["location"]
        with SessionLocal() as s:
            assert services.get_channel(s) is None


def test_oauth_exchange_error_reported_without_secret(fake_oauth):
    fake_oauth.instances.clear()
    # First instance used by login; configure next created instance error.
    with TestClient(app) as client:
        login = client.get("/api/auth/google/login").json()
        state = _state_from_url(login["authorize_url"])
        fake_oauth.instances[0].exchange_error = YouTubeError(
            "Code expiré, réessayez.", code="invalid_request", http_status=400
        )
        r = client.get("/api/auth/google/callback", params={"code": "bad", "state": state}, follow_redirects=False)
        assert r.status_code == 302
        loc = r.headers["location"]
        assert "youtube=error" in loc
        assert "test-client-secret" not in loc
        with SessionLocal() as s:
            assert services.get_channel(s) is None


def test_disconnect_revokes_and_removes_channel(fake_oauth):
    with TestClient(app) as client:
        login = client.get("/api/auth/google/login").json()
        state = _state_from_url(login["authorize_url"])
        # channel listing required -> use a fake client factory
        server = YouTubeMockServer()
        set_client_factory(lambda: YouTubeClient(transport=httpx.MockTransport(server.handler)))
        r = client.get("/api/auth/google/callback", params={"code": "ok", "state": state}, follow_redirects=False)
        assert "youtube=connected" in r.headers["location"]
        assert client.post("/api/youtube/disconnect").status_code == 200
        assert fake_oauth.instances[-1].revoked == ["test-refresh-token"]
        with SessionLocal() as s:
            assert services.get_channel(s) is None


def test_access_token_refresh_and_revoked_refresh_token(fake_oauth):
    key = get_settings().token_encryption_key
    assert key
    with SessionLocal() as s:
        ch = Channel(
            channel_id="UC_X",
            title="X",
            access_token_enc=encrypt_secret("stale-token"),
            refresh_token_enc=encrypt_secret("refresh-x"),
            token_expires_at=utcnow() - timedelta(minutes=5),
            status="connected",
            is_simulation=False,
        )
        s.add(ch)
        s.commit()
        token = services.get_access_token(s, ch)
        assert token == "fresh-access-token"
        assert decrypt_secret(ch.access_token_enc) == "fresh-access-token"
        assert ch.status == "connected"

        # Now the refresh token is revoked on Google's side.
        fake_oauth.next_refresh_error = YouTubeError(
            "Autorisation Google révoquée.", code="reauth_required", requires_reauth=True, http_status=400
        )
        ch.token_expires_at = utcnow() - timedelta(minutes=5)
        s.commit()
        with pytest.raises(YouTubeError) as exc:
            services.get_access_token(s, ch)
        assert exc.value.requires_reauth
        s.refresh(ch)
        assert ch.status == "reauth_required"
        with pytest.raises(services.ServiceError) as sexc:
            services.require_channel(s)
        assert sexc.value.code == "reauth_required"


def test_google_not_configured_gives_clear_error(real_env, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")
    from app.config import reset_settings_cache

    reset_settings_cache()
    with TestClient(app) as client:
        r = client.get("/api/auth/google/login")
        assert r.status_code == 503
        assert r.json()["code"] == "google_not_configured"
