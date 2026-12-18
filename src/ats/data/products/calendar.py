"""Read-only calendar data product with as-of versions and quality lineage."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from ...config import REPO_ROOT
from ..stores.schedule_calendar import ScheduleCalendarStore

INDEX_NOTICE_WINDOW_DAYS = 14
_NEW_YORK = ZoneInfo("America/New_York")


class ScheduleCalendarProduct:
    def __init__(self, store: ScheduleCalendarStore | None = None,
                 *, config_dir: str | Path | None = None):
        self.store = store or ScheduleCalendarStore()
        self.config_dir = Path(config_dir or REPO_ROOT / "config")

    def next_earnings_date(self, entity: str, *, as_of: datetime | None = None) -> str:
        """The next published earnings date for one issuer (from a source or registered by hand), "" if unknown."""
        point = as_of or datetime.now(timezone.utc)
        prefix = f"earnings:{entity.upper()}:"
        events = self.store.events(as_of=point, start=point.date(), event_types=("earnings",), limit=5000)
        return next((row["event_date"] for row in events if row["event_id"].startswith(prefix)), "")

    def index_inclusion_notices(self, *, as_of: datetime | None = None,
                                window_days: int = INDEX_NOTICE_WINDOW_DAYS) -> list[dict[str, Any]]:
        """Index inclusions whose rebalance or effective date falls in the next `window_days` calendar days.

        Display only (l1-model-layer-coverage D1): no route, no risk rule reads these.
        """
        point = as_of or datetime.now(timezone.utc)
        today = point.astimezone(_NEW_YORK).date()
        last = today + timedelta(days=window_days)
        rows = self.store.events(as_of=point, start=today - timedelta(days=window_days), end=last,
                                 event_types=("index_inclusion",), limit=500)
        notices = []
        for row in rows:
            meta = (row.get("payload") or {}).get("metadata") or {}
            rebalance, effective = meta.get("rebalance_date", ""), meta.get("effective_date", "")
            if not any(day and today <= date.fromisoformat(day) <= last for day in (rebalance, effective)):
                continue
            notices.append({"event_id": row["event_id"], "entity": meta.get("entity", ""),
                            "index": meta.get("index", ""), "announced_on": meta.get("announced_on", ""),
                            "rebalance_date": rebalance, "effective_date": effective,
                            "source_url": meta.get("source_url", "")})
        return notices

    def snapshot(self, *, as_of: datetime | None = None, start: date | None = None,
                 end: date | None = None, event_types: tuple[str, ...] = (),
                 include_cancelled: bool = False, limit: int = 500) -> dict[str, Any]:
        point = as_of or datetime.now(timezone.utc)
        events = self.store.events(as_of=point, start=start, end=end,
                                   event_types=event_types,
                                   include_cancelled=include_cancelled, limit=limit)
        source_runs = self.store.source_runs(as_of=point, limit=10_000)
        conflicts = self.store.candidates(review_status="conflict", as_of=point, limit=10_000)
        pending = self.store.candidates(review_status="pending_identity", as_of=point, limit=10_000)
        latest_by_source = {}
        for run in source_runs:
            latest_by_source.setdefault(run["source_id"], run)
        completed = [run for run in source_runs if run["status"] in {"complete", "partial"}]
        latest = max(completed, key=lambda item: item["finished_at"], default=None)
        now = point.astimezone(timezone.utc)
        threshold = self._freshness_slo_seconds()
        age = None
        if latest and latest.get("finished_at"):
            age = max(0.0, (now - datetime.fromisoformat(latest["finished_at"])).total_seconds())
        latest_success_by_source = {}
        for run in completed:
            latest_success_by_source.setdefault(run["source_id"], run)
        source_freshness = {}
        for source_id in latest_by_source:
            success = latest_success_by_source.get(source_id)
            source_age = (max(0.0, (now - datetime.fromisoformat(success["finished_at"])).total_seconds())
                          if success and success.get("finished_at") else None)
            source_freshness[source_id] = {
                "refresh_age_seconds": source_age,
                "status": "stale" if source_age is None or source_age > threshold else "ok",
            }
        quality = "ok"
        if conflicts or any(event["quality_status"] == "conflict" for event in events):
            quality = "conflict"
        elif latest is None or any(item["status"] == "stale" for item in source_freshness.values()):
            quality = "stale"
        elif any(run["status"] in {"partial", "failed"}
                 for run in latest_by_source.values()):
            quality = "degraded"
        elif any(event["quality_status"] == "unknown" for event in events):
            quality = "degraded"
        return {
            "product": "schedule_calendar",
            "as_of": now.isoformat(),
            "events": events,
            "quality": {
                "status": quality,
                "conflicting_candidates": len(conflicts),
                "identity_quarantine": len(pending),
                "freshness_slo_seconds": threshold,
                "latest_successful_refresh": latest,
                "refresh_age_seconds": age,
                "latest_by_source": latest_by_source,
                "source_freshness": source_freshness,
            },
            "lineage": {
                "source_runs": source_runs,
                "event_sources": {
                    event["event_id"]: event["sources"] for event in events
                },
            },
        }

    def _freshness_slo_seconds(self) -> int:
        path = self.config_dir / "data" / "schedule_calendar.yaml"
        try:
            config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return int(config.get("freshness_slo_hours", 48)) * 3600
        except (OSError, ValueError, TypeError):
            return 48 * 3600


def schedule_calendar_snapshot(**kwargs) -> dict[str, Any]:
    return ScheduleCalendarProduct().snapshot(**kwargs)


def index_inclusion_lines(notices: list[dict[str, Any]]) -> list[str]:
    """One plain line per notice, shared by the Chief context and the risk daily report."""
    return [f"{n['entity']} 纳入 {n['index']}：宣布 {n['announced_on']}，{n['rebalance_date']} 收盘指数基金调仓，"
            f"{n['effective_date']} 开盘前生效（只显示，不设交易规则；来源 {n['source_url']}）" for n in notices]


__all__ = ["ScheduleCalendarProduct", "index_inclusion_lines", "schedule_calendar_snapshot"]
