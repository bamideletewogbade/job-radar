"""Cheap rule-based filters that run before any AI call."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from .models import Job


def _pattern(terms: list[str]) -> re.Pattern:
    parts = []
    for t in terms:
        t = t.strip().lower()
        if not t:
            continue
        prefix = t.endswith("*")
        body = re.escape(t.rstrip("*"))
        parts.append(rf"(?<![a-z0-9]){body}" + ("" if prefix else r"(?![a-z0-9])"))
    return re.compile("|".join(parts), re.I)


class Filters:
    def __init__(self, cfg: dict):
        self.include = _pattern(cfg["roles"]["include"])
        self.exclude = _pattern(cfg["roles"]["exclude"])
        loc = cfg["location"]
        self.loc_open = _pattern(loc["open"])
        self.loc_maybe = _pattern(loc["maybe"])
        self.loc_blocked = _pattern(loc["blocked"])
        self.max_age = timedelta(hours=cfg["run"]["max_age_hours"])
        self.lagos_max_age = timedelta(hours=cfg["run"].get("lagos_max_age_hours", 168))

    def title_ok(self, job: Job) -> bool:
        t = job.title.lower()
        return bool(self.include.search(t)) and not self.exclude.search(t)

    def fresh(self, job: Job) -> bool:
        limit = self.lagos_max_age if job.track == "Lagos Hybrid" else self.max_age
        return job.posted is None or datetime.now(timezone.utc) - job.posted <= limit

    def location_ok(self, job: Job) -> bool:
        if job.track == "Lagos Hybrid":
            return True  # Claude decides hybrid vs onsite from the description
        loc = (job.location or "").strip()
        if not loc:
            return True
        if self.loc_open.search(loc):
            return True
        if self.loc_blocked.search(loc):
            return False
        return bool(self.loc_maybe.search(loc))

    def why_rejected(self, job: Job) -> str | None:
        if not job.url or not job.title:
            return "incomplete"
        if not self.fresh(job):
            return "too old"
        if not self.title_ok(job):
            return "title"
        if not self.location_ok(job):
            return "location"
        return None
