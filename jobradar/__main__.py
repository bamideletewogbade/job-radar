"""Job Radar: collect -> dedupe -> filter -> score with AI -> write to Notion.

  python -m jobradar             full run (needs GEMINI_API_KEY and NOTION_TOKEN)
  python -m jobradar --dry-run   collect and filter only; no AI calls, no Notion writes
  python -m jobradar --no-notion score with AI but print results instead of writing to Notion
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tomllib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import sources
from .email_alerts import fetch_alert_jobs
from .filters import Filters
from .models import Job
from .state import Seen

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("jobradar")


def collect(cfg: dict, llm) -> list[Job]:
    on = cfg["sources"]
    plan = [
        ("remotive", sources.remotive), ("remoteok", sources.remoteok), ("himalayas", sources.himalayas),
        ("weworkremotely", sources.weworkremotely), ("jobicy", sources.jobicy), ("arbeitnow", sources.arbeitnow),
        ("jsearch", lambda: sources.jsearch(cfg["jsearch"]["lagos_queries"], cfg["jsearch"]["remote_queries"])),
        ("email_alerts", lambda: fetch_alert_jobs(cfg["email"]["senders"], cfg["email"]["lookback_days"], llm)),
    ]
    jobs: list[Job] = []
    for name, fn in plan:
        if not on.get(name, False):
            continue
        try:
            got = fn()
            log.info("%-15s %4d jobs", name, len(got))
            jobs += [sources.lagos_track(j) for j in got]
        except Exception as e:
            log.warning("%-15s FAILED: %s", name, e)
    return jobs


def priority(job: Job) -> tuple:
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    return (job.track != "Lagos Hybrid", job.source != "Glassdoor alert", -(job.posted or oldest).timestamp())


def main() -> int:
    ap = argparse.ArgumentParser(description="Job Radar")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-notion", action="store_true")
    ap.add_argument("--limit", type=int, help="override max_to_score")
    ap.add_argument("--only", help="comma-separated sources to run this time, e.g. jsearch or remotive,himalayas")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    cfg = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
    if args.only:
        wanted = {s.strip().lower() for s in args.only.split(",") if s.strip()}
        cfg["sources"] = {name: name in wanted for name in cfg["sources"]}
    profile = (ROOT / "profile.md").read_text(encoding="utf-8")
    limit = args.limit or cfg["run"]["max_to_score"]

    scorer = writer = llm = None
    if not args.dry_run:
        from .llm import ENV_KEY, make_llm
        provider = cfg["ai"].get("provider", "gemini")
        missing = [k for k in [ENV_KEY.get(provider, "")] + ([] if args.no_notion else ["NOTION_TOKEN"])
                   if k and not os.environ.get(k)]
        if missing:
            log.error("Missing secret(s): %s. Add them in GitHub: Settings > Secrets and variables > Actions.",
                      ", ".join(missing))
            return 1
        if not args.no_notion:
            from .notion import NotionWriter
            writer = NotionWriter(cfg["notion"]["data_source_id"])
        from .scorer import Scorer
        llm = make_llm(cfg["ai"])
        scorer = Scorer(llm, profile, cfg["run"]["max_description_chars"], cfg["ai"].get("parallel", 2))

    jobs = collect(cfg, llm)
    seen = Seen()
    filters = Filters(cfg)

    unique: dict[str, Job] = {}
    reasons = Counter()
    for j in jobs:
        if j.key in unique:
            reasons["duplicate"] += 1
            continue
        if j.key in seen or j.url_key in seen:
            reasons["already seen"] += 1
            continue
        why = filters.why_rejected(j)
        if why:
            reasons[why] += 1
            continue
        unique[j.key] = j

    candidates = sorted(unique.values(), key=priority)
    to_score = candidates[:limit]
    log.info("Collected %d | dropped: %s | %d pass filters | scoring %d",
             len(jobs), dict(reasons), len(candidates), len(to_score))

    if args.dry_run:
        for j in to_score:
            posted = j.posted.date().isoformat() if j.posted else "?"
            print(f"[{j.track:12}] {j.title[:60]:60} | {j.company[:25]:25} | {j.location[:30]:30} | {j.source} | {posted}")
        return 0

    results = scorer.score_all(to_score)

    min_fit = cfg["run"]["min_fit_for_notion"]
    kept = []
    for job, score in results:
        if score is None:
            continue  # not marked seen, so it is retried next run
        log.info("score %3d %-8s %s @ %s", score.fit, score.verdict, job.title[:60], job.company[:30])
        if job.track == "Lagos Hybrid" and score.work_mode == "onsite" or score.fit < min_fit:
            seen.add(job.key, job.url_key)
            continue
        kept.append((job, score))

    kept.sort(key=lambda x: -x[1].fit)
    written = 0
    for job, score in kept:
        if writer:
            if writer.add(job, score):
                written += 1
                seen.add(job.key, job.url_key)  # only marked done once it is safely in Notion
        else:
            seen.add(job.key, job.url_key)
            print(f"{score.fit:3} {score.verdict:8} [{job.track}] {job.title} @ {job.company}\n"
                  f"    {job.url}\n    why: {score.why}\n    flags: {score.red_flags or '-'}")
    seen.save()

    summary = (f"Scored {sum(1 for _, s in results if s)} of {len(to_score)} jobs; "
               f"{len(kept)} scored {min_fit}+; {written} written to Notion.")
    log.info(summary)
    if writer and written < len(kept):
        log.error("%d job(s) could not be saved to Notion (see warnings above); they will be retried next run.",
                  len(kept) - written)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"## Job Radar\n\n{summary}\n\n")
            for job, score in kept[:15]:
                f.write(f"- **{score.fit}** [{job.title} @ {job.company}]({job.url}) ({job.track})\n")
    return 1 if writer and written < len(kept) else 0


if __name__ == "__main__":
    sys.exit(main())
