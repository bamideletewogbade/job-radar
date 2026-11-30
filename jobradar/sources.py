"""Collectors for each job source. Each returns a list of Job and never raises:
a failing source is logged and skipped so one outage doesn't break the whole run."""
from __future__ import annotations

import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from .models import Job, clean_html, to_utc

log = logging.getLogger(__name__)
UA = {"User-Agent": "job-radar/1.0 (personal job search; links back to original postings)"}
TIMEOUT = 30


def _get_json(url: str, **kw):
    timeout = kw.pop("timeout", TIMEOUT)
    r = requests.get(url, headers={**UA, **kw.pop("headers", {})}, timeout=timeout, **kw)
    r.raise_for_status()
    return r.json()


def _iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return to_utc(datetime.fromisoformat(s.replace("Z", "+00:00")))
    except ValueError:
        return None


def _salary(lo, hi, cur="USD", period="") -> str:
    if not lo and not hi:
        return ""
    f = lambda v: f"{int(float(v)):,}" if v else "?"
    return f"{cur or ''} {f(lo)}–{f(hi)} {period or ''}".strip()


# ---------------------------------------------------------------- remote boards

def remotive() -> list[Job]:
    # Remotive asks for at most ~4 calls a day and a link back to their posting (we store their URL).
    data = _get_json("https://remotive.com/api/remote-jobs", params={"category": "software-dev"})
    jobs = []
    for j in data.get("jobs", []):
        jobs.append(Job(
            source="Remotive", title=j.get("title", ""), company=j.get("company_name", ""),
            url=j.get("url", ""), location=j.get("candidate_required_location", ""),
            description=clean_html(j.get("description")), salary=j.get("salary") or "",
            posted=_iso(j.get("publication_date")), tags=j.get("tags") or [],
        ))
    return jobs


def remoteok() -> list[Job]:
    data = _get_json("https://remoteok.com/api")
    jobs = []
    for j in data[1:]:  # first element is a legal notice
        jobs.append(Job(
            source="RemoteOK", title=j.get("position", ""), company=j.get("company", ""),
            url=j.get("url", ""), location=j.get("location", ""),
            description=clean_html(j.get("description")),
            salary=_salary(j.get("salary_min"), j.get("salary_max"), "USD", "/yr"),
            posted=_iso(j.get("date")), tags=j.get("tags") or [],
        ))
    return jobs


def himalayas() -> list[Job]:
    jobs, seen = [], set()
    for q in ["backend engineer", "full stack engineer", "python", "AI engineer", "machine learning engineer", "LLM"]:
        data = _get_json("https://himalayas.app/jobs/api/search", params={"q": q, "worldwide": "true"})
        for j in data.get("jobs", []):
            if j.get("guid") in seen:
                continue
            seen.add(j.get("guid"))
            locs = j.get("locationRestrictions") or []
            posted = j.get("pubDate")
            jobs.append(Job(
                source="Himalayas", title=j.get("title", ""), company=j.get("companyName", ""),
                url=j.get("applicationLink") or j.get("guid", ""),
                location=", ".join(locs) if locs else "Worldwide",
                description=clean_html(j.get("description") or j.get("excerpt")),
                salary=_salary(j.get("minSalary"), j.get("maxSalary"), j.get("currency"), j.get("salaryPeriod") or ""),
                posted=datetime.fromtimestamp(posted, tz=timezone.utc) if isinstance(posted, (int, float)) else _iso(posted),
                tags=(j.get("categories") or []) + ([j["seniority"]] if isinstance(j.get("seniority"), str) else []),
            ))
    return jobs


def weworkremotely() -> list[Job]:
    jobs = []
    for cat in ["remote-back-end-programming-jobs", "remote-full-stack-programming-jobs"]:
        r = requests.get(f"https://weworkremotely.com/categories/{cat}.rss", headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        for item in root.iter("item"):
            t = (item.findtext("title") or "")
            company, _, title = t.partition(": ")
            if not title:
                company, title = "", t
            pub = item.findtext("pubDate")
            jobs.append(Job(
                source="We Work Remotely", title=title.strip(), company=company.strip(),
                url=item.findtext("link") or "", location=item.findtext("region") or "",
                description=clean_html(item.findtext("description")),
                posted=to_utc(parsedate_to_datetime(pub)) if pub else None,
            ))
    return jobs


def jobicy() -> list[Job]:
    jobs, seen = [], set()
    for tag in ["python", "backend", "machine learning", "full stack", "ai"]:
        data = _get_json("https://jobicy.com/api/jobs", params={"count": 50, "tag": tag})
        for j in data.get("jobs", []):
            if j.get("id") in seen:
                continue
            seen.add(j.get("id"))
            geo = j.get("jobGeo") or ""
            jobs.append(Job(
                source="Jobicy", title=clean_html(j.get("jobTitle")), company=j.get("companyName", ""),
                url=j.get("url", ""), location=geo if isinstance(geo, str) else ", ".join(geo),
                description=clean_html(j.get("jobDescription") or j.get("jobExcerpt")),
                salary=_salary(j.get("annualSalaryMin"), j.get("annualSalaryMax"), j.get("salaryCurrency"), "/yr"),
                posted=_iso(j.get("pubDate")),
            ))
    return jobs


def arbeitnow() -> list[Job]:
    data = _get_json("https://www.arbeitnow.com/api/job-board-api")
    jobs = []
    for j in data.get("data", []):
        if not j.get("remote"):
            continue
        ts = j.get("created_at")
        jobs.append(Job(
            source="Arbeitnow", title=j.get("title", ""), company=j.get("company_name", ""),
            url=j.get("url", ""), location=j.get("location", ""),
            description=clean_html(j.get("description")),
            posted=datetime.fromtimestamp(ts, tz=timezone.utc) if ts else None, tags=j.get("tags") or [],
        ))
    return jobs


# ---------------------------------------------------------------- JSearch (Google Jobs)

def jsearch(lagos_queries: list[str], remote_queries: list[str]) -> list[Job]:
    """JSearch on RapidAPI aggregates Google for Jobs, which includes listings from Glassdoor,
    LinkedIn, Indeed and company sites."""
    key = os.environ.get("RAPIDAPI_KEY")
    if not key:
        log.info("JSearch skipped: RAPIDAPI_KEY not set")
        return []
    headers = {"X-RapidAPI-Key": key, "X-RapidAPI-Host": "jsearch.p.rapidapi.com"}
    jobs = []
    for n, (q, track) in enumerate([(q, "Lagos Hybrid") for q in lagos_queries] +
                                   [(q, "Remote") for q in remote_queries]):
        if n:
            time.sleep(1.5)  # the free plan allows about one request per second
        params = {"query": q, "num_pages": 1}
        if track == "Lagos Hybrid":
            # fewer Lagos postings exist, so look back a week instead of 3 days
            params.update(country="ng", date_posted="week")
        else:
            params.update(work_from_home="true", date_posted="3days")
        try:
            data = _get_json("https://jsearch.p.rapidapi.com/search-v2", params=params, headers=headers, timeout=75)
        except Exception as e:  # one failed query shouldn't drop the rest
            body = getattr(getattr(e, "response", None), "text", "")[:300]
            log.warning("JSearch query %r failed: %s %s", q, e, body)
            continue
        items = data.get("data") if isinstance(data, dict) else None
        if isinstance(items, dict):  # v5 nests the list next to a pagination cursor
            items = next((v for k, v in items.items() if k in ("jobs", "data", "results") and isinstance(v, list)),
                         None)
        if not isinstance(items, list):
            log.warning("JSearch query %r: unexpected response shape: %s", q, str(data)[:300])
            continue
        log.info("JSearch %r: %d results", q, len(items))
        for j in items:
            loc = ", ".join(x for x in [j.get("job_city"), j.get("job_state"), j.get("job_country")] if x)
            if track == "Remote" and not j.get("job_is_remote"):
                continue
            publisher = j.get("job_publisher") or ""
            jobs.append(Job(
                source="JSearch", title=j.get("job_title", ""), company=j.get("employer_name", ""),
                url=j.get("job_apply_link") or j.get("job_google_link") or "",
                location=loc or ("Remote" if j.get("job_is_remote") else ""), track=track,
                description=clean_html(j.get("job_description")),
                salary=_salary(j.get("job_min_salary"), j.get("job_max_salary"),
                               j.get("job_salary_currency"), j.get("job_salary_period") or ""),
                posted=_iso(j.get("job_posted_at_datetime_utc")),
                tags=[f"via {publisher}"] if publisher else [],
            ))
    return jobs


def lagos_track(job: Job) -> Job:
    if re.search(r"\blagos\b", job.location, re.I):
        job.track = "Lagos Hybrid"
    return job
