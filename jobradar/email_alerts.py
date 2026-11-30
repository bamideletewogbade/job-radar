"""Reads job-alert emails (Glassdoor, Jobberman, LinkedIn, ...) from Gmail over IMAP and has Claude
pull the job listings out of them. This is how Glassdoor jobs get in without scraping Glassdoor:
you set up saved-search alerts on Glassdoor, and Glassdoor emails the matches to you."""
from __future__ import annotations

import email
import imaplib
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header

import anthropic
from pydantic import BaseModel

from .models import Job, clean_html

log = logging.getLogger(__name__)


class AlertJob(BaseModel):
    title: str
    company: str
    location: str
    url: str
    salary: str
    snippet: str


class AlertJobs(BaseModel):
    jobs: list[AlertJob]


EXTRACT_PROMPT = """Below is a job-alert email. List every job posting in it.
For each, give the title, company, location (as written, e.g. "Lagos (Hybrid)" or "Remote"),
the job's link exactly as it appears (empty string if none), salary if shown (else empty string),
and a short snippet of any description text shown (else empty string).
Skip ads, "jobs you may like" headers, and footer links that are not individual job postings.

<email subject="{subject}">
{body}
</email>"""


def _body_with_links(msg: email.message.Message) -> str:
    html_part, text_part = None, None
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype == "text/html" and html_part is None:
            html_part = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        elif ctype == "text/plain" and text_part is None:
            text_part = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
    if html_part:
        # keep link targets so the extractor can return them: <a href="X">Text</a> -> Text [X]
        html_part = re.sub(r'(?is)<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', r"\2 [\1]", html_part)
        return clean_html(html_part)
    return text_part or ""


def fetch_alert_jobs(senders: list[str], lookback_days: int, client: anthropic.Anthropic | None,
                     model: str) -> list[Job]:
    user, pw = os.environ.get("GMAIL_USER"), os.environ.get("GMAIL_APP_PASSWORD")
    if not (user and pw):
        log.info("Email alerts skipped: GMAIL_USER / GMAIL_APP_PASSWORD not set")
        return []
    if client is None:
        log.info("Email alerts skipped: no Claude client (dry run)")
        return []

    since = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%d-%b-%Y")
    jobs: list[Job] = []
    with imaplib.IMAP4_SSL("imap.gmail.com") as imap:
        imap.login(user, pw)
        imap.select("INBOX", readonly=True)  # read-only: never marks or moves your mail
        for sender in senders:
            status, data = imap.search(None, "SINCE", since, "FROM", f'"{sender}"')
            if status != "OK":
                continue
            for num in data[0].split():
                _, msg_data = imap.fetch(num, "(BODY.PEEK[])")
                msg = email.message_from_bytes(msg_data[0][1])
                subject = str(make_header(decode_header(msg.get("Subject", ""))))
                body = _body_with_links(msg)[:60000]
                is_glassdoor = "glassdoor" in sender
                try:
                    resp = client.messages.parse(
                        model=model,
                        max_tokens=16000,
                        output_config={"effort": "low"},
                        messages=[{"role": "user", "content": EXTRACT_PROMPT.format(subject=subject, body=body)}],
                        output_format=AlertJobs,
                    )
                except anthropic.APIError as e:
                    log.warning("Could not extract jobs from %r: %s", subject, e)
                    continue
                if resp.stop_reason == "refusal" or resp.parsed_output is None:
                    continue
                for a in resp.parsed_output.jobs:
                    lagos = bool(re.search(r"\blagos\b", a.location, re.I))
                    jobs.append(Job(
                        source="Glassdoor alert" if is_glassdoor else "Email alert",
                        title=a.title, company=a.company, url=a.url, location=a.location,
                        track="Lagos Hybrid" if lagos else "Remote",
                        description=a.snippet, salary=a.salary,
                        posted=datetime.now(timezone.utc),
                        tags=[f"alert email: {subject[:80]}"],
                    ))
    log.info("Email alerts: %d jobs extracted", len(jobs))
    return jobs
