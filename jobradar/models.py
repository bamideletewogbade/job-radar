from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class Job:
    source: str               # matches a "Source" option in Notion
    title: str
    company: str
    url: str
    location: str = ""        # location restriction as the source states it
    track: str = "Remote"     # "Remote" or "Lagos Hybrid"
    description: str = ""
    salary: str = ""
    posted: datetime | None = None
    tags: list[str] = field(default_factory=list)

    def __post_init__(self):
        # some feeds send titles with HTML entities like "&#8211;" or "&amp;"
        self.title = html.unescape(html.unescape(self.title or "")).strip()
        self.company = html.unescape(html.unescape(self.company or "")).strip()

    @property
    def key(self) -> str:
        """Stable identity across sources: the same role at the same company counts once."""
        norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
        return hashlib.sha1(f"{norm(self.company)}|{norm(self.title)}".encode()).hexdigest()[:16]

    @property
    def url_key(self) -> str:
        return hashlib.sha1(self.url.split("?")[0].rstrip("/").lower().encode()).hexdigest()[:16]


def clean_html(text: str | None) -> str:
    """Turn HTML job descriptions into plain text."""
    if not text:
        return ""
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "\n- ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
