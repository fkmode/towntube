"""Unit tests for the official Google OAuth + YouTube REST client using httpx.MockTransport."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.youtube_api import (
    GoogleOAuth,
    YouTubeClient,
    YouTubeError,
    build_insert_metadata,
    classify_google_error,
    format_rfc3339,
)


def test_build_insert_metadata_schedule_forces_private():
    meta = build_insert_metadata(
        title="Titre",
        description="Desc",
        tags=["a", "b"],
        category_id="24",
        language="fr",
        privacy_status="public",
        publish_at=datetime(2026, 12, 31, 15, 30, tzinfo=timezone.utc),
    )
    assert meta["snippet"]["title"] == "Titre"
    assert meta["snippet"]["tags"] == ["a", "b"]
    assert meta["snippet"]["defaultLanguage"] == "fr"
    assert meta["status"]["privacyStatus"] == "private"
    assert meta["status"]["publishAt"] == "2026-12-31T15:30:00Z"


def test_build_insert_metadata_immediate_keeps_chosen_privacy():
    meta = build_insert_metadata(
        title="T",
        description="",
        tags=[],
        category_id="24",
        language="en",
        privacy_status="unlisted",
        publish_at=None,
    )
    assert meta["status"]["privacyStatus"] == "unlisted"
    assert "publishAt" not in meta["status"]


def test_classify_google_error():
    quota = classify_google_error(
        403, {"error": {"message": "Quota", "errors": [{"reason": "quotaExceeded"}]}}
    )
    assert quota.quota_exceeded and quota.retryable and quota.code == "quota_exceeded"

    upload_limit = classify_google_error(
        403, {"error": {"message": "Limit", "errors": [{"reason": "uploadLimitExceeded"}]}}
    )
    assert upload_limit.quota_exceeded and upload_limit.retryable

    reauth = classify_google_error(401, {"error": {"message": "Invalid Credentials"}})
    assert reauth.requires_reauth and not reauth.retryable and reauth.code == "reauth_required"

    temp = classify_google_error(
        500, {"error": {"message": "Backend", "errors": [{"reason": "backendError"}]}}
    )
    assert temp.retryable and not temp.quota_exceeded

    bad = classify_google_error(
        400, {"error": {"message": "Bad title", "errors": [{"reason": "invalidTitle"}]}}
    )
    assert not bad.retryable and bad.code == "invalid_request"

    forbidden = classify_google_error(
        403, {"error": {"message": "Forbidden", "errors": [{"reason": "forbidden"}]}}
    )
    assert not forbidden.retryable and forbidden.code == "forbidden"

    rate = classify_google_error(429, {"error": {"message": "Too many"}})
    assert rate.retryable and rate.code == "rate_limited"

    # Tokens must never leak through error messages.
    leak = classify_google_error(
        500, {"error": {"message": "bad token ya29.a0AfH6SMBsecretTOKENvalue123"}}
    )
    assert "ya29." not in leak.message


def test_google_oauth_flow_with_mock_transport():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/token":
            form = parse_qs(request.content.decode())
            if form.get("grant_type") == ["authorization_code"]:
                return httpx.Response(
                    200,
                    json={
                        "access_token": "ya29.access",
                        "refresh_token": "1//refresh",
                        "expires_in": 3600,
                        "scope": "https://www.googleapis.com/auth/youtube.upload",
                        "token_type": "Bearer",
                    },
                )
            if form.get("refresh_token") == ["revoked"]:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "revoked"})
            return httpx.Response(200, json={"access_token": "ya29.new", "expires_in": 3600})
        if request.url.path == "/revoke":
            return httpx.Response(200)
        return httpx.Response(404)

    with GoogleOAuth(transport=httpx.MockTransport(handler)) as oauth:
        url = oauth.authorize_url(
            "state-123",
            client_id="cid",
            redirect_uri="http://localhost:3000/api/auth/google/callback",
            scopes="https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.force-ssl",
        )
        q = parse_qs(urlparse(url).query)
        assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
        assert q["access_type"] == ["offline"]
        assert q["prompt"] == ["consent"]
        assert q["state"] == ["state-123"]
        assert q["response_type"] == ["code"]
        assert q["redirect_uri"] == ["http://localhost:3000/api/auth/google/callback"]
        assert "youtube.force-ssl" in q["scope"][0]

        tokens = oauth.exchange_code(
            "auth-code",
            client_id="cid",
            client_secret="csecret",
            redirect_uri="http://localhost:3000/api/auth/google/callback",
        )
        assert tokens["refresh_token"] == "1//refresh"
        form = parse_qs(calls[-1].content.decode())
        assert form["grant_type"] == ["authorization_code"]
        assert form["code"] == ["auth-code"]

        refreshed = oauth.refresh("1//refresh", client_id="cid", client_secret="csecret")
        assert refreshed["access_token"] == "ya29.new"

        with pytest.raises(YouTubeError) as exc:
            oauth.refresh("revoked", client_id="cid", client_secret="csecret")
        assert exc.value.requires_reauth and exc.value.code == "reauth_required"

        oauth.revoke("1//refresh")
        assert calls[-1].url.path == "/revoke"


class YouTubeMockServer:
    """Tiny stateful fake of YouTube Data API used through httpx.MockTransport."""

    def __init__(self) -> None:
        self.session_seq = 0
        self.sessions: dict[str, dict] = {}
        self.videos: dict[str, dict] = {}
        self.video_seq = 0
        self.requests: list[httpx.Request] = []
        self.thumbnail_calls: list[str] = []
        self.update_calls: list[dict] = []
        self.quota_403_once = False
        self.fail_thumbnail_status: int | None = None
        self.lose_final_response = False
        self.fail_chunk_times = 0
        self.fail_chunk_after_data: int | None = None
        self.fail_initiate_status: int | None = None
        self.thumbnail_before_processed = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/youtube/v3/channels":
            assert request.url.params.get("mine") == "true"
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "UC_REAL_123",
                            "snippet": {
                                "title": "Ma vraie chaîne",
                                "thumbnails": {"default": {"url": "https://img.example/t.jpg"}},
                            },
                        }
                    ]
                },
            )
        if path == "/upload/youtube/v3/videos" and request.method == "POST":
            if self.fail_initiate_status:
                status = self.fail_initiate_status
                self.fail_initiate_status = None
                return httpx.Response(
                    status,
                    json={"error": {"message": "Simulated refusal", "errors": [{"reason": "invalidRequest"}]}},
                )
            if self.quota_403_once:
                self.quota_403_once = False
                return httpx.Response(
                    403,
                    json={"error": {"message": "Quota exceeded", "errors": [{"reason": "quotaExceeded"}]}},
                )
            self.session_seq += 1
            sid = f"sess{self.session_seq}"
            body = json.loads(request.content.decode())
            self.sessions[sid] = {
                "metadata": body,
                "total": int(request.headers["X-Upload-Content-Length"]),
                "data": bytearray(),
                "done": False,
                "video_id": None,
                "mime": request.headers.get("X-Upload-Content-Type"),
            }
            return httpx.Response(
                200,
                headers={"Location": f"https://mock.googleapis.com/upload/session/{sid}"},
            )
        if path.startswith("/upload/session/"):
            sid = path.rsplit("/", 1)[-1]
            sess = self.sessions.get(sid)
            if sess is None:
                return httpx.Response(404, json={"error": {"message": "session expired"}})
            cr = request.headers.get("Content-Range", "")
            if cr.startswith("bytes */"):
                if sess["done"]:
                    return httpx.Response(200, json=self._video_json(sess["video_id"]))
                if sess["data"]:
                    return httpx.Response(
                        308, headers={"Range": f"bytes=0-{len(sess['data']) - 1}"}
                    )
                return httpx.Response(308)
            # chunk upload
            if self.fail_chunk_times > 0 and (
                self.fail_chunk_after_data is None or len(sess["data"]) >= self.fail_chunk_after_data
            ):
                self.fail_chunk_times -= 1
                raise httpx.ConnectError("simulated network interruption", request=request)
            start_end, total = cr.replace("bytes ", "").split("/")
            start, _end = (int(x) for x in start_end.split("-"))
            assert start == len(sess["data"]), f"unexpected offset {start} != {len(sess['data'])}"
            assert int(total) == sess["total"]
            sess["data"].extend(request.content)
            if len(sess["data"]) >= sess["total"]:
                self.video_seq += 1
                vid = f"vid{self.video_seq:08d}"
                sess["done"] = True
                sess["video_id"] = vid
                meta = sess["metadata"]
                status = dict(meta["status"])
                self.videos[vid] = {
                    "id": vid,
                    "snippet": dict(meta["snippet"]),
                    "status": status,
                    "processingDetails": {"processingStatus": "processing"},
                    "polls_before_ready": 1,
                }
                if self.lose_final_response:
                    self.lose_final_response = False
                    raise httpx.ConnectError("response lost after finalize", request=request)
                return httpx.Response(200, json=self._video_json(vid))
            return httpx.Response(308, headers={"Range": f"bytes=0-{len(sess['data']) - 1}"})
        if path == "/youtube/v3/videos" and request.method == "GET":
            vid = request.url.params.get("id", "")
            video = self.videos.get(vid)
            if video is None:
                return httpx.Response(200, json={"items": []})
            if video["polls_before_ready"] > 0:
                video["polls_before_ready"] -= 1
            else:
                video["processingDetails"]["processingStatus"] = "succeeded"
                video["status"]["uploadStatus"] = "processed"
            parts = request.url.params.get("part", "").split(",")
            item = {"id": vid}
            if "snippet" in parts:
                item["snippet"] = video["snippet"]
            if "status" in parts:
                item["status"] = video["status"]
            if "processingDetails" in parts:
                item["processingDetails"] = video["processingDetails"]
            return httpx.Response(200, json={"items": [item]})
        if path == "/youtube/v3/videos" and request.method == "PUT":
            body = json.loads(request.content.decode())
            assert request.url.params.get("part") == "snippet,status"
            assert body["snippet"].get("title")
            assert body["snippet"].get("categoryId")
            self.update_calls.append(body)
            vid = body["id"]
            video = self.videos[vid]
            video["snippet"] = dict(body["snippet"])
            status = dict(body["status"])
            merged_status = dict(video["status"])
            merged_status.update(status)
            if "publishAt" not in status:
                merged_status.pop("publishAt", None)
            video["status"] = merged_status
            return httpx.Response(200, json=self._video_json(vid, parts=("snippet", "status")))
        if path == "/upload/youtube/v3/thumbnails/set" and request.method == "POST":
            vid = request.url.params.get("videoId")
            if self.fail_thumbnail_status:
                status_code = self.fail_thumbnail_status
                self.fail_thumbnail_status = None
                return httpx.Response(
                    status_code,
                    json={"error": {"message": "Thumbnail refused", "errors": [{"reason": "invalidImage"}]}},
                )
            video = self.videos.get(vid)
            if video and video["processingDetails"]["processingStatus"] != "succeeded":
                self.thumbnail_before_processed = True
                return httpx.Response(
                    400,
                    json={"error": {"message": "Video is still processing", "errors": [{"reason": "processing"}]}},
                )
            self.thumbnail_calls.append(vid)
            return httpx.Response(200, json={"items": [{"default": {"url": "https://img.example/x.jpg"}}]})
        return httpx.Response(404, json={"error": {"message": "not found: " + path}})

    def _video_json(self, vid: str, parts=("snippet", "status", "processingDetails")) -> dict:
        v = self.videos[vid]
        item = {"id": vid}
        if "snippet" in parts:
            item["snippet"] = v["snippet"]
        if "status" in parts:
            item["status"] = v["status"]
        if "processingDetails" in parts:
            item["processingDetails"] = v["processingDetails"]
        return item


def _client_for(server: YouTubeMockServer) -> YouTubeClient:
    return YouTubeClient(transport=httpx.MockTransport(server.handler))


def test_youtube_client_channels_resumable_thumbnail_and_errors():
    server = YouTubeMockServer()
    client = _client_for(server)
    try:
        channel = client.channels_mine("tok")
        assert channel["id"] == "UC_REAL_123"
        assert server.requests[-1].headers["Authorization"] == "Bearer tok"

        meta = build_insert_metadata(
            title="Titre",
            description="Desc",
            tags=["x"],
            category_id="24",
            language="en",
            privacy_status="private",
            publish_at=datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        )
        data = bytes(range(256)) * 2000  # 512 000 bytes -> 2 chunks of 262 144
        chunk = 262144
        location = client.initiate_resumable("tok", meta, len(data), "video/mp4")
        assert location.startswith("https://mock.googleapis.com/upload/session/")
        init_req = server.requests[-1]
        assert init_req.url.params["uploadType"] == "resumable"
        assert init_req.url.params["part"] == "snippet,status"
        assert init_req.headers["X-Upload-Content-Length"] == str(len(data))
        assert init_req.headers["X-Upload-Content-Type"] == "video/mp4"
        assert json.loads(init_req.content)["status"]["publishAt"] == "2027-01-02T03:04:05Z"

        st = client.upload_chunk(location, "tok", data[:chunk], 0, len(data), "video/mp4")
        assert not st.done and st.offset == chunk
        put_req = server.requests[-1]
        assert put_req.headers["Content-Range"] == f"bytes 0-{chunk - 1}/{len(data)}"
        assert put_req.headers["Content-Length"] == str(chunk)

        st = client.upload_chunk(location, "tok", data[chunk:], chunk, len(data), "video/mp4")
        assert st.done and st.video and st.video["id"] == "vid00000001"

        # Status query after completion returns the video.
        st2 = client.query_upload_status(location, "tok", len(data))
        assert st2.done and st2.video["id"] == "vid00000001"

        # Processing must reach "succeeded" before thumbnails.set (mock enforces it).
        video = client.get_video("tok", "vid00000001")
        assert video["processingDetails"]["processingStatus"] == "processing"
        video = client.get_video("tok", "vid00000001")
        assert video["processingDetails"]["processingStatus"] == "succeeded"

        thumb = b"\xff\xd8\xff\xe0fakejpeg"
        client.set_thumbnail("tok", "vid00000001", thumb, "image/jpeg")
        assert "vid00000001" in server.thumbnail_calls
        assert server.thumbnail_before_processed is False
        thumb_req = server.requests[-1]
        assert thumb_req.headers["Content-Type"] == "image/jpeg"
        assert thumb_req.url.params["uploadType"] == "media"
        assert thumb_req.content == thumb

        # Quota 403 is classified as quota exceeded + retryable.
        server.quota_403_once = True
        with pytest.raises(YouTubeError) as exc:
            client.initiate_resumable("tok", meta, 10, "video/mp4")
        assert exc.value.quota_exceeded and exc.value.retryable

        # Network errors are retryable.
        server.fail_chunk_times = 1
        with pytest.raises(YouTubeError) as exc:
            client.upload_chunk(location, "tok", b"x", 0, 1, "video/mp4")
        assert exc.value.retryable and exc.value.code == "network_error"

        # 401 requires re-auth.
        def handler_401(request):
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})

        with YouTubeClient(transport=httpx.MockTransport(handler_401)) as c401:
            with pytest.raises(YouTubeError) as exc:
                c401.channels_mine("expired")
            assert exc.value.requires_reauth
    finally:
        client.close()


def test_youtube_client_upload_session_expired():
    server = YouTubeMockServer()
    with _client_for(server) as client:
        with pytest.raises(YouTubeError) as exc:
            client.upload_chunk("https://mock.googleapis.com/upload/session/unknown", "tok", b"a", 0, 1, "video/mp4")
        assert exc.value.code == "upload_session_expired" and not exc.value.retryable
