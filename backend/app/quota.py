"""Estimated YouTube API quota tracking (official costs, configurable daily limits)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import ApiUsage, utcnow

PACIFIC = ZoneInfo("America/Los_Angeles")


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def pacific_day_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    now = _as_utc(now or utcnow())
    local = now.astimezone(PACIFIC)
    start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def log_usage(
    session: Session,
    method: str,
    units: int,
    *,
    publication_id: str | None = None,
    http_status: int | None = None,
    quota_error: bool = False,
    detail: str | None = None,
) -> None:
    if get_settings().simulation_mode:
        # Simulated calls never reach Google and consume no real quota.
        return
    session.add(
        ApiUsage(
            ts=utcnow(),
            method=method,
            units=units,
            publication_id=publication_id,
            http_status=http_status,
            quota_error=quota_error,
            detail=(detail or "")[:400] or None,
        )
    )


def quota_summary(session: Session, now: datetime | None = None) -> dict:
    settings = get_settings()
    start, end = pacific_day_bounds(now)
    rows = session.execute(
        select(ApiUsage.method, func.coalesce(func.sum(ApiUsage.units), 0), func.count(ApiUsage.id))
        .where(ApiUsage.ts >= start, ApiUsage.ts < end)
        .group_by(ApiUsage.method)
    ).all()
    by_method = {m: {"units": int(u or 0), "calls": int(c or 0)} for m, u, c in rows}
    units_used = sum(v["units"] for v in by_method.values())
    # Quota units are only counted for calls that actually went through.
    uploads_used = int(
        session.execute(
            select(func.count(ApiUsage.id)).where(
                ApiUsage.ts >= start,
                ApiUsage.ts < end,
                ApiUsage.method == "videos.insert",
                ApiUsage.units > 0,
            )
        ).scalar()
        or 0
    )
    quota_errors = session.execute(
        select(ApiUsage)
        .where(ApiUsage.quota_error.is_(True))
        .order_by(ApiUsage.ts.desc())
        .limit(10)
    ).scalars().all()
    return {
        "date_pacific": start.astimezone(PACIFIC).date().isoformat(),
        "timezone": "America/Los_Angeles",
        "reset_at": end.isoformat().replace("+00:00", "Z"),
        "units_used": units_used,
        "units_limit": settings.daily_quota_units,
        "units_remaining": max(0, settings.daily_quota_units - units_used),
        "uploads_used": uploads_used,
        "uploads_limit": settings.daily_upload_limit,
        "uploads_remaining": max(0, settings.daily_upload_limit - uploads_used),
        "by_method": by_method,
        "costs": {
            "videos.insert": 1600,
            "videos.list": 1,
            "videos.update": 50,
            "thumbnails.set": 50,
            "channels.list": 1,
        },
        "note": "Estimation locale basée sur les coûts documentés et des limites configurables (non garanties).",
        "quota_errors": [
            {
                "at": _as_utc(e.ts).isoformat().replace("+00:00", "Z"),
                "method": e.method,
                "http_status": e.http_status,
                "detail": e.detail,
            }
            for e in quota_errors
        ],
    }
