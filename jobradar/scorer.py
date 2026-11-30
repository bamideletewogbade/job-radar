"""Scores each job against the candidate profile with the AI model, returning structured JSON."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from pydantic import BaseModel

from .models import Job

log = logging.getLogger(__name__)


class JobScore(BaseModel):
    fit: int                                   # 0-100
    verdict: Literal["Strong", "Good", "Stretch", "Weak"]
    role_types: list[Literal["Backend", "Fullstack", "AI/ML", "Other"]]
    work_mode: Literal["remote", "hybrid", "onsite", "unclear"]
    can_hire_from_africa: Literal["yes", "no", "unclear"]
    why: str                                   # 1-2 sentences: why it fits
    red_flags: str                             # short; empty string if none
    salary: str                                # as stated, or empty string


SYSTEM = """You screen job postings for one candidate and score how well each fits them.

<candidate_profile>
{profile}
</candidate_profile>

How to score (fit, 0-100):
- 85-100 "Strong": core stack and seniority match, in a target role family, and the candidate can apply from where they are.
- 70-84 "Good": solid match with one or two gaps they could reasonably close.
- 50-69 "Stretch": adjacent role, or seniority or stack gaps, but worth a look.
- under 50 "Weak": wrong role family, much too senior or junior, or the candidate is excluded.

Eligibility matters most. If a remote job is limited to countries or work authorisation the candidate
lacks (for example "US only", "must be based in the EU", "must have UK right to work"), set
can_hire_from_africa to "no" and score it under 40. If the posting doesn't say, use "unclear" and don't
penalise heavily. For Lagos jobs, set work_mode from the posting text; the candidate wants hybrid or remote.

"why" is one or two plain sentences naming the specific overlap (stack, domain, experience).
"red_flags" lists concrete concerns briefly (eligibility, time-zone demands, seniority gap, missing must-have skills); use an empty string if there are none.
"salary" repeats any pay stated in the posting, else an empty string.
Judge only from the posting text; if it is very short (for example from an alert email), score on the title and company and say so in red_flags."""


def _job_text(job: Job, max_chars: int) -> str:
    desc = job.description or "(no description provided)"
    if len(desc) > max_chars:
        desc = desc[:max_chars] + "\n[description shortened]"
    return (
        f"<job>\nTitle: {job.title}\nCompany: {job.company}\nTrack: {job.track}\n"
        f"Location restriction: {job.location or 'none stated'}\nSalary listed: {job.salary or 'not listed'}\n"
        f"Tags: {', '.join(job.tags)}\nSource: {job.source}\n\nDescription:\n{desc}\n</job>"
    )


class Scorer:
    def __init__(self, llm, profile: str, max_chars: int, workers: int = 2):
        self.llm = llm
        self.system = SYSTEM.format(profile=profile)
        self.max_chars = max_chars
        self.workers = workers

    def score(self, job: Job) -> JobScore | None:
        s = self.llm.parse(self.system, _job_text(job, self.max_chars), JobScore)
        if s is None:
            log.warning("No score for %s @ %s", job.title, job.company)
            return None
        s.fit = max(0, min(100, s.fit))
        return s

    def score_all(self, jobs: list[Job]) -> list[tuple[Job, JobScore | None]]:
        if not jobs:
            return []
        # One job first (warms any prompt cache), then the rest in parallel within the rate limit.
        first = [(jobs[0], self.score(jobs[0]))]
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            rest = list(zip(jobs[1:], pool.map(self.score, jobs[1:])))
        return first + rest
