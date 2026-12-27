"""Official Google OAuth 2.0 + YouTube Data API v3 client (no third-party SDK).

Only httpx is used so the code runs on Linux ARM64 and Windows without native deps.
The browser never talks to Google: the backend performs every API call.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlencode

import httpx

from .config import get_settings

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
YOUTUBE_UPLOAD_BASE = "https://www.googleapis.com/upload/youtube/v3"

QUOTA_COSTS = {
    "channels.list": 1,
    "videos.insert": 1600,
    "videos.list": 1,
    "videos.update": 50,
    "thumbnails.set": 50,
    "videos.delete": 50,
}

QUOTA_REASONS = {
    "quotaExceeded",
    "dailyLimitExceeded",
    "uploadLimitExceeded",
    "rateLimitExceeded",
    "userRateLimitExceeded",
}
RETRYABLE_REASONS = QUOTA_REASONS | {
    "backendError",
    "internalError",
    "serviceUnavailable",
    "transientError",
}


class YouTubeError(Exception):
    def __init__(
        self,
        message: str,
        *,
        code: str = "youtube_error",
        http_status: int | None = None,
        retryable: bool = False,
        quota_exceeded: bool = False,
        requires_reauth: bool = False,
        reason: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.retryable = retryable
        self.quota_exceeded = quota_exceeded
        self.requires_reauth = requires_reauth
        self.reason = reason


@dataclass
class UploadStatus:
    done: bool
    offset: int = 0
    video: dict[str, Any] | None = None


def format_rfc3339(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def classify_google_error(status_code: int, payload: Any, fallback: str = "") -> YouTubeError:
    reason = None
    message = fallback
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            message = err.get("message") or message
            errors = err.get("errors")
            if isinstance(errors, list) and errors:
                reason = errors[0].get("reason")
            if not reason and isinstance(err.get("status"), str):
                reason = err.get("status")
        elif isinstance(err, str):
            message = err
    message = (message or f"Erreur YouTube HTTP {status_code}")[:600]
    # Never leak bearer tokens that could appear in a malformed response.
    message = re.sub(r"ya29\.[A-Za-z0-9_\-\.]+", "[token]", message)

    if reason in QUOTA_REASONS:
        return YouTubeError(
            "Quota YouTube dépassé ou limite temporaire atteinte (" + str(reason) + "). "
            "Réessai automatique planifié; vérifiez le quota dans Paramètres.",
            code="quota_exceeded",
            http_status=status_code,
            retryable=True,
            quota_exceeded=True,
            reason=reason,
        )
    if status_code == 401:
        return YouTubeError(
            "Jeton Google expiré ou révoqué. Reconnectez votre chaîne YouTube dans Paramètres.",
            code="reauth_required",
            http_status=401,
            requires_reauth=True,
            reason=reason,
        )
    if status_code == 429:
        return YouTubeError(
            "Limite de requêtes YouTube atteinte. Nouvel essai automatique.",
            code="rate_limited",
            http_status=429,
            retryable=True,
            reason=reason,
        )
    if status_code >= 500 or reason in RETRYABLE_REASONS:
        return YouTubeError(
            "Erreur temporaire du serveur Google. Nouvel essai automatique.",
            code="google_temporary_error",
            http_status=status_code,
            retryable=True,
            reason=reason,
        )
    if status_code == 404:
        return YouTubeError(
            "Ressource introuvable sur YouTube: " + message,
            code="not_found",
            http_status=404,
            retryable=False,
            reason=reason,
        )
    if status_code == 400:
        return YouTubeError(
            "Requête refusée par YouTube: " + message,
            code="invalid_request",
            http_status=status_code,
            retryable=False,
            reason=reason,
        )
    if status_code == 403:
        return YouTubeError(
            "Accès refusé par YouTube: " + message,
            code="forbidden",
            http_status=status_code,
            retryable=False,
            reason=reason,
        )
    return YouTubeError(
        f"Erreur YouTube HTTP {status_code}: {message}",
        code="youtube_error",
        http_status=status_code,
        retryable=status_code >= 500,
        reason=reason,
    )


def _timeout() -> httpx.Timeout:
    return httpx.Timeout(connect=20.0, read=180.0, write=180.0, pool=20.0)


class GoogleOAuth:
    """Authorization Code flow with offline access and refresh-token support."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(timeout=_timeout(), transport=transport, follow_redirects=False)

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def authorize_url(self, state: str, *, client_id: str, redirect_uri: str, scopes: str) -> str:
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scopes,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    def exchange_code(self, code: str, *, client_id: str, client_secret: str, redirect_uri: str) -> dict:
        r = self._post_token(
            {
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        )
        return r

    def refresh(self, refresh_token: str, *, client_id: str, client_secret: str) -> dict:
        return self._post_token(
            {
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
            }
        )

    def revoke(self, token: str) -> None:
        try:
            self._client.post(GOOGLE_REVOKE_URL, data={"token": token})
        except httpx.HTTPError:
            pass  # local disconnect still succeeds

    def _post_token(self, data: dict) -> dict:
        try:
            r = self._client.post(GOOGLE_TOKEN_URL, data=data)
        except httpx.HTTPError as exc:
            raise YouTubeError(
                "Connexion à Google impossible. Vérifiez le réseau du serveur.",
                code="network_error",
                retryable=True,
            ) from exc
        if r.status_code >= 400:
            payload = _safe_json(r)
            err = payload.get("error") if isinstance(payload, dict) else None
            if err == "invalid_grant":
                raise YouTubeError(
                    "Autorisation Google révoquée ou expirée. Reconnectez votre chaîne YouTube.",
                    code="reauth_required",
                    http_status=r.status_code,
                    requires_reauth=True,
                    reason="invalid_grant",
                )
            raise classify_google_error(r.status_code, payload, "Échange OAuth refusé par Google")
        return r.json()


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return None


def _parse_range_offset(header: str | None) -> int:
    if not header:
        return 0
    m = re.search(r"bytes=(\d+)-(\d+)", header)
    if not m:
        return 0
    return int(m.group(2)) + 1


class YouTubeClient:
    """Thin REST client for YouTube Data API v3 (resumable uploads included)."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(timeout=_timeout(), transport=transport, follow_redirects=False)

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            return self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise YouTubeError(
                "Connexion interrompue avec Google. L'opération sera reprise automatiquement.",
                code="network_error",
                retryable=True,
            ) from exc

    def _raise(self, resp: httpx.Response, fallback: str = "") -> None:
        raise classify_google_error(resp.status_code, _safe_json(resp), fallback)

    @staticmethod
    def _headers(access_token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {access_token}"}

    # ---- channels
    def channels_mine(self, access_token: str) -> dict:
        r = self._send(
            "GET",
            f"{YOUTUBE_API_BASE}/channels",
            params={"part": "snippet", "mine": "true"},
            headers=self._headers(access_token),
        )
        if r.status_code >= 400:
            self._raise(r, "Lecture de la chaîne impossible")
        data = _safe_json(r) or {}
        items = data.get("items") or []
        if not items:
            raise YouTubeError(
                "Aucune chaîne YouTube trouvée pour ce compte Google.",
                code="no_channel",
                http_status=404,
            )
        return items[0]

    # ---- resumable upload (videos.insert)
    def initiate_resumable(
        self,
        access_token: str,
        metadata: dict,
        total_size: int,
        mime_type: str,
    ) -> str:
        headers = {
            **self._headers(access_token),
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(total_size),
            "X-Upload-Content-Type": mime_type or "application/octet-stream",
        }
        r = self._send(
            "POST",
            f"{YOUTUBE_UPLOAD_BASE}/videos",
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers=headers,
            content=_json_bytes(metadata),
        )
        if r.status_code >= 400:
            self._raise(r, "Démarrage de l'upload refusé")
        location = r.headers.get("Location")
        if not location:
            raise YouTubeError(
                "Google n'a pas renvoyé d'URL de session d'upload.",
                code="missing_upload_location",
                http_status=r.status_code,
                retryable=True,
            )
        return location

    def upload_chunk(
        self,
        session_uri: str,
        access_token: str,
        data: bytes,
        start: int,
        total: int,
        mime_type: str,
    ) -> UploadStatus:
        end = start + len(data) - 1
        headers = {
            **self._headers(access_token),
            "Content-Type": mime_type or "application/octet-stream",
            "Content-Range": f"bytes {start}-{end}/{total}",
            "Content-Length": str(len(data)),
        }
        r = self._send("PUT", session_uri, headers=headers, content=data)
        return self._parse_upload_response(r)

    def query_upload_status(self, session_uri: str, access_token: str, total: int) -> UploadStatus:
        headers = {
            **self._headers(access_token),
            "Content-Range": f"bytes */{total}",
            "Content-Length": "0",
        }
        r = self._send("PUT", session_uri, headers=headers)
        return self._parse_upload_response(r)

    def _parse_upload_response(self, r: httpx.Response) -> UploadStatus:
        if r.status_code == 308:
            return UploadStatus(done=False, offset=_parse_range_offset(r.headers.get("Range")))
        if r.status_code in (200, 201):
            payload = _safe_json(r) or {}
            return UploadStatus(done=True, offset=0, video=payload)
        if r.status_code == 404:
            raise YouTubeError(
                "Session d'upload expirée ou introuvable.",
                code="upload_session_expired",
                http_status=404,
                retryable=False,
                reason="upload_session_expired",
            )
        self._raise(r, "Échec de l'envoi du fichier vidéo")
        raise AssertionError("unreachable")

    # ---- videos
    def get_video(self, access_token: str, video_id: str, parts: str = "processingDetails,status,snippet") -> dict | None:
        r = self._send(
            "GET",
            f"{YOUTUBE_API_BASE}/videos",
            params={"part": parts, "id": video_id},
            headers=self._headers(access_token),
        )
        if r.status_code >= 400:
            self._raise(r, "Lecture des informations de la vidéo impossible")
        items = (_safe_json(r) or {}).get("items") or []
        return items[0] if items else None

    def update_video(self, access_token: str, body: dict, part: str = "snippet,status") -> dict:
        r = self._send(
            "PUT",
            f"{YOUTUBE_API_BASE}/videos",
            params={"part": part},
            headers={**self._headers(access_token), "Content-Type": "application/json"},
            content=_json_bytes(body),
        )
        if r.status_code >= 400:
            self._raise(r, "Mise à jour de la vidéo refusée")
        return _safe_json(r) or {}

    # ---- thumbnails
    def set_thumbnail(self, access_token: str, video_id: str, image: bytes, mime_type: str) -> dict:
        r = self._send(
            "POST",
            f"{YOUTUBE_UPLOAD_BASE}/thumbnails/set",
            params={"videoId": video_id, "uploadType": "media"},
            headers={**self._headers(access_token), "Content-Type": mime_type},
            content=image,
        )
        if r.status_code >= 400:
            self._raise(r, "Envoi de la miniature refusé")
        return _safe_json(r) or {}


def _json_bytes(data: dict) -> bytes:
    import json

    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def build_insert_metadata(
    *,
    title: str,
    description: str,
    tags: list[str],
    category_id: str,
    language: str,
    privacy_status: str,
    publish_at: datetime | None,
) -> dict:
    snippet: dict[str, Any] = {
        "title": title,
        "description": description or "",
        "tags": tags or [],
        "categoryId": str(category_id),
    }
    if language:
        snippet["defaultLanguage"] = language
    status: dict[str, Any] = {
        # Scheduled videos MUST be private + publishAt (official rule).
        "privacyStatus": "private" if publish_at else privacy_status,
        "selfDeclaredMadeForKids": False,
    }
    if publish_at:
        status["publishAt"] = format_rfc3339(publish_at)
    return {"snippet": snippet, "status": status}


# --------------------------------------------------------------------------- simulation
# The simulated "YouTube" keeps a tiny JSON registry in STORAGE_PATH so privacy /
# publishAt / metadata edits behave like the real API across the API and worker
# processes (and across restarts). Nothing here ever talks to Google.

_SIM_LOCK = threading.Lock()


def _sim_state_path():
    from pathlib import Path

    base = Path(get_settings().storage_path)
    base.mkdir(parents=True, exist_ok=True)
    return base / "sim_state.json"


def _sim_load() -> dict:
    try:
        data = json.loads(_sim_state_path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("sessions", {})
            data.setdefault("videos", {})
            return data
    except (OSError, ValueError):
        pass
    return {"sessions": {}, "videos": {}}


def _sim_save(state: dict) -> None:
    path = _sim_state_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, path)


def force_simulated_publish_due(video_id: str) -> None:
    """Test helper: pretend the scheduled time of a simulated video has passed."""
    with _SIM_LOCK:
        state = _sim_load()
        rec = state["videos"].get(video_id)
        if rec is not None:
            rec.setdefault("status", {})["publishAt"] = "2000-01-01T00:00:00Z"
            _sim_save(state)


class SimulatedYouTubeClient:
    """Simulation engine used ONLY when SIMULATION_MODE=true (clearly flagged everywhere)."""

    def __init__(self, *, delay: float = 0.0) -> None:
        self._delay = delay

    def channels_mine(self, access_token: str) -> dict:
        return {
            "id": "UC_SIMULATION_DEMO",
            "snippet": {
                "title": "Chaîne de démonstration (simulation)",
                "thumbnails": {"default": {"url": ""}},
            },
        }

    def initiate_resumable(self, access_token: str, metadata: dict, total_size: int, mime_type: str) -> str:
        session_uri = "sim://upload/" + uuid.uuid4().hex
        with _SIM_LOCK:
            state = _sim_load()
            state["sessions"][session_uri] = {"metadata": metadata or {}}
            _sim_save(state)
        return session_uri

    def upload_chunk(self, session_uri: str, access_token: str, data: bytes, start: int, total: int, mime_type: str) -> UploadStatus:
        if self._delay:
            time.sleep(self._delay)
        end = start + len(data)
        if end < total:
            return UploadStatus(done=False, offset=end)
        video_id = "sim" + uuid.uuid4().hex[:8]
        with _SIM_LOCK:
            state = _sim_load()
            session = state["sessions"].pop(session_uri, None) or {}
            meta = session.get("metadata") or {}
            status = dict(meta.get("status") or {})
            status.setdefault("privacyStatus", "private")
            status["uploadStatus"] = "processed"
            # Official rule: a scheduled video is private until publishAt.
            if status.get("publishAt"):
                status["privacyStatus"] = "private"
            snippet = dict(meta.get("snippet") or {"title": "simulation"})
            state["videos"][video_id] = {"snippet": snippet, "status": status, "processing": "succeeded"}
            _sim_save(state)
        return UploadStatus(done=True, offset=total, video={"id": video_id, "snippet": snippet})

    def query_upload_status(self, session_uri: str, access_token: str, total: int) -> UploadStatus:
        return UploadStatus(done=False, offset=0)

    def get_video(self, access_token: str, video_id: str, parts: str = "processingDetails,status,snippet") -> dict | None:
        now = datetime.now(timezone.utc)
        with _SIM_LOCK:
            state = _sim_load()
            rec = state["videos"].get(video_id)
            if rec is None:
                return {
                    "id": video_id,
                    "processingDetails": {"processingStatus": "succeeded"},
                    "status": {"privacyStatus": "public", "uploadStatus": "processed"},
                    "snippet": {"title": "simulation"},
                }
            status = dict(rec.get("status") or {})
            publish_at = status.get("publishAt")
            if publish_at:
                try:
                    due = datetime.fromisoformat(str(publish_at).replace("Z", "+00:00"))
                    if due.tzinfo is None:
                        due = due.replace(tzinfo=timezone.utc)
                except ValueError:
                    due = None
                if due is not None and due <= now:
                    # Like YouTube: the scheduled video becomes public at publishAt.
                    status["privacyStatus"] = "public"
                    status.pop("publishAt", None)
                    rec["status"] = status
                    _sim_save(state)
            return {
                "id": video_id,
                "processingDetails": {"processingStatus": rec.get("processing", "succeeded")},
                "status": status,
                "snippet": rec.get("snippet") or {},
            }

    def update_video(self, access_token: str, body: dict, part: str = "snippet,status") -> dict:
        video_id = str(body.get("id") or "")
        with _SIM_LOCK:
            state = _sim_load()
            rec = state["videos"].get(video_id)
            if rec is None:
                return dict(body)
            snippet = dict(rec.get("snippet") or {})
            if body.get("snippet"):
                snippet.update(body["snippet"])
            status = dict(rec.get("status") or {})
            incoming = dict(body.get("status") or {})
            if incoming:
                if incoming.get("publishAt"):
                    incoming["privacyStatus"] = "private"
                else:
                    status.pop("publishAt", None)
                status.update(incoming)
            rec["snippet"] = snippet
            rec["status"] = status
            state["videos"][video_id] = rec
            _sim_save(state)
            return {"id": video_id, "snippet": snippet, "status": status}

    def set_thumbnail(self, access_token: str, video_id: str, image: bytes, mime_type: str) -> dict:
        return {"items": [{"default": {"url": ""}}]}


ClientFactory = Callable[[], Any]
_client_factory: ClientFactory | None = None


def set_client_factory(factory: ClientFactory | None) -> None:
    """Test hook: inject a custom client implementation."""
    global _client_factory
    _client_factory = factory


def make_youtube_client() -> Any:
    if _client_factory is not None:
        return _client_factory()
    if get_settings().simulation_mode:
        return SimulatedYouTubeClient()
    return YouTubeClient()
