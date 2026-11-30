"""Writes scored jobs into the Notion "Job Radar" database through the Notion API."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone

import requests

from .models import Job
from .scorer import JobScore

log = logging.getLogger(__name__)
API = "https://api.notion.com/v1"
NOTION_VERSION = "2025-09-03"


def _text(s: str, limit: int = 1900) -> list[dict]:
    s = (s or "").strip()
    return [{"type": "text", "text": {"content": s[:limit]}}] if s else []


def _chunks(s: str, size: int = 1900, max_blocks: int = 40) -> list[str]:
    return [s[i:i + size] for i in range(0, min(len(s), size * max_blocks), size)]


class NotionWriter:
    def __init__(self, data_source_id: str):
        token = os.environ.get("NOTION_TOKEN")
        if not token:
            raise RuntimeError("NOTION_TOKEN is not set")
        self.data_source_id = data_source_id
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        })

    def add(self, job: Job, score: JobScore) -> bool:
        today = datetime.now(timezone.utc).date().isoformat()
        props = {
            "Role": {"title": _text(job.title, 200)},
            "Company": {"rich_text": _text(job.company)},
            "Fit": {"number": score.fit},
            "Verdict": {"select": {"name": score.verdict}},
            "Track": {"select": {"name": job.track}},
            "Role Type": {"multi_select": [{"name": r} for r in dict.fromkeys(score.role_types)]},
            "Status": {"select": {"name": "New"}},
            "Link": {"url": job.url[:2000]},
            "Source": {"select": {"name": job.source}},
            "Location": {"rich_text": _text(job.location or "Not stated")},
            "Salary": {"rich_text": _text(score.salary or job.salary)},
            "Why it fits": {"rich_text": _text(score.why)},
            "Red flags": {"rich_text": _text(score.red_flags)},
            "Found": {"date": {"start": today}},
        }
        if job.posted:
            props["Posted"] = {"date": {"start": job.posted.date().isoformat()}}

        children = [
            {"type": "callout", "callout": {
                "icon": {"type": "emoji", "emoji": "🎯"},
                "rich_text": _text(f"Fit {score.fit}/100 ({score.verdict}). {score.why}")}},
        ]
        if score.red_flags:
            children.append({"type": "callout", "callout": {
                "icon": {"type": "emoji", "emoji": "⚠️"}, "rich_text": _text(score.red_flags)}})
        children.append({"type": "paragraph", "paragraph": {"rich_text": [{
            "type": "text", "text": {"content": "Open the original posting", "link": {"url": job.url[:2000]}}}]}})
        if job.description:
            children.append({"type": "heading_3", "heading_3": {"rich_text": _text("Job description")}})
            children += [{"type": "paragraph", "paragraph": {"rich_text": _text(c)}}
                         for c in _chunks(job.description)]

        body = {
            "parent": {"type": "data_source_id", "data_source_id": self.data_source_id},
            "properties": props,
            "children": children,
        }
        for attempt in range(4):
            r = self.session.post(f"{API}/pages", json=body, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(float(r.headers.get("Retry-After", 2 ** attempt)))
                continue
            if r.ok:
                return True
            log.warning("Notion rejected %s @ %s: %s %s", job.title, job.company, r.status_code, r.text[:300])
            return False
        return False
