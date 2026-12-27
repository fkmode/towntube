import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, BigInteger
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


# Publication statuses
DRAFT = "DRAFT"
QUEUED = "QUEUED"
UPLOADING = "UPLOADING"
PROCESSING = "PROCESSING"
SCHEDULED = "SCHEDULED"
PUBLISHED = "PUBLISHED"
FAILED = "FAILED"
CANCELLED = "CANCELLED"
ALL_STATUSES = (DRAFT, QUEUED, UPLOADING, PROCESSING, SCHEDULED, PUBLISHED, FAILED, CANCELLED)

# Job statuses / types
JOB_PENDING = "PENDING"
JOB_RUNNING = "RUNNING"
JOB_DONE = "DONE"
JOB_FAILED = "FAILED"
JOB_CANCELLED = "CANCELLED"

JOB_UPLOAD = "UPLOAD"
JOB_PROCESS = "PROCESS"
JOB_THUMBNAIL = "THUMBNAIL"
JOB_STATUS_SYNC = "STATUS_SYNC"

# Thumbnail statuses
THUMB_NONE = "NONE"
THUMB_PENDING = "PENDING"
THUMB_SENT = "SENT"
THUMB_FAILED = "FAILED"


class Channel(Base):
    """Connected YouTube channel (single-user app, one active row at a time)."""
    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    thumbnail_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scopes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="connected")  # connected / reauth_required
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_simulation: Mapped[bool] = mapped_column(Boolean, default=False)
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class OAuthState(Base):
    __tablename__ = "oauth_states"

    state: Mapped[str] = mapped_column(String(128), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)


class Publication(Base):
    __tablename__ = "publications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    client_token: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    is_simulation: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(32), default="upload")  # upload / buffer_csv

    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    category_id: Mapped[str] = mapped_column(String(10), default="24")
    language: Mapped[str] = mapped_column(String(16), default="en")
    privacy_status: Mapped[str] = mapped_column(String(16), default="private")
    publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    stored_video_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_original_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_size: Mapped[int] = mapped_column(BigInteger, default=0)
    video_mime: Mapped[str | None] = mapped_column(String(128), nullable=True)
    video_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_cleaned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    stored_thumbnail_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumbnail_original_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumbnail_mime: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thumbnail_size: Mapped[int] = mapped_column(Integer, default=0)
    thumbnail_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thumbnail_status: Mapped[str] = mapped_column(String(16), default=THUMB_NONE)
    thumbnail_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(16), default=DRAFT, index=True)

    youtube_video_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    youtube_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    youtube_processing_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    youtube_privacy_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    youtube_publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    upload_session_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    upload_offset: Mapped[int] = mapped_column(BigInteger, default=0)
    upload_total: Mapped[int] = mapped_column(BigInteger, default=0)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    jobs: Mapped[list["Job"]] = relationship(
        back_populates="publication", cascade="all, delete-orphan", order_by="Job.created_at"
    )


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    publication_id: Mapped[str] = mapped_column(ForeignKey("publications.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16), default=JOB_PENDING, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    publication: Mapped[Publication] = relationship(back_populates="jobs")


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ApiUsage(Base):
    __tablename__ = "api_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    method: Mapped[str] = mapped_column(String(64))
    units: Mapped[int] = mapped_column(Integer, default=0)
    publication_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quota_error: Mapped[bool] = mapped_column(Boolean, default=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
