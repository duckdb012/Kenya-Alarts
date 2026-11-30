#!/usr/bin/env python3
"""Kenya actuarial job scanner — orchestration entrypoint.

Flow:
    fetch all sources → title prefilter → description enrichment → full
    assessment → freshness/dedup → state.json → conditional email.

Usage:
    python scanner.py                  # full run (may send email)
    python scanner.py --dry-run        # no email, no state writes, preview only
    python scanner.py --dry-run --write-state
    python scanner.py --list-sources
"""

from __future__ import annotations

import argparse
import copy
import os
import re
from zoneinfo import ZoneInfo
import json
import logging
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from emailer import build_html, send_email
from filters import (
    CATEGORY_CORE,
    CATEGORY_PENSIONS,
    pension_focus,
    STATE_RETENTION_DAYS,
    assess,
    is_closing_soon,
    is_expired,
    iso,
    normalize_text,
    normalize_title_for_dedup,
    parse_deadline,
    parse_iso,
    publication_date,
    FRESHNESS_DAYS,
    prefilter_title,
)
from sources import (
    MANUAL_SOURCES,
    SOURCE_SPECS,
    Job,
    fetch_description,
    _clean_url,
)

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / "state.json"
PREVIEW_PATH = ROOT / "digest-preview.html"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("scanner")


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
def load_state() -> dict:
    if not STATE_PATH.exists():
        return {}
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("state.json must contain an object; refusing to overwrite it")
        return data
    except json.JSONDecodeError:
        raise ValueError("state.json corrupt; restore a valid copy before scanning")


def save_state(state: dict) -> None:
    temporary = STATE_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, STATE_PATH)


def prune_state(state: dict, today: date) -> dict:
    cutoff = today - timedelta(days=STATE_RETENTION_DAYS)
    pruned = {}
    for url, meta in state.items():
        try:
            first = parse_iso(meta.get("last_seen") or meta.get("first_seen", "1970-01-01"))
        except (ValueError, TypeError, AttributeError):
            pruned[url] = meta  # Preserve malformed historical records for repair.
            continue
        if first >= cutoff:
            pruned[url] = meta
    removed = len(state) - len(pruned)
    if removed:
        log.info("Pruned %d state entries older than %d days", removed, STATE_RETENTION_DAYS)
    return pruned


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------
def collect_jobs() -> tuple[list[Job], list[str], dict]:
    jobs: list[Job] = []
    warnings: list[str] = []
    stats: dict[str, dict] = {}

    for spec in SOURCE_SPECS:
        log.info("Scanning %s …", spec.name)
        try:
            batch, err = spec.fetcher()
        except Exception as exc:  # noqa: BLE001 - never let one source abort the run
            log.exception("Unhandled error in %s", spec.name)
            batch, err = [], f"{spec.name} scan failed — {exc}"

        if not isinstance(batch, list):
            err = f"{spec.name}: malformed listing response"
            batch = []
        batch = [j for j in batch if isinstance(j, Job) and isinstance(j.title, str)
                 and isinstance(j.url, str) and j.url.startswith(("https://", "http://"))]
        for job in batch:
            job.region = spec.region
            job.priority = spec.priority
            job.needs_enrich = job.needs_enrich and spec.needs_enrich
        stats[spec.name] = {"count": len(batch), "error": err}
        if err:
            warnings.append(err if err.startswith("⚠️") else f"⚠️ {err}")
            log.warning("%s: %s", spec.name, err)
        jobs.extend(batch)

    return jobs, warnings, stats


def enrich_descriptions(jobs: list[Job], limit: int, budget_seconds: int = 300) -> int:
    """Fetch full descriptions for candidates that need them. Returns failures.

    Bounded by both a request count and a wall-clock budget so one slow site
    cannot stall the whole scan.
    """
    import time

    started = time.monotonic()
    fetched = 0
    failures = 0
    for job in jobs:
        if fetched >= limit or (time.monotonic() - started) > budget_seconds:
            break
        if not job.needs_enrich:
            continue
        text = fetch_description(job.url, job=job)
        fetched += 1
        if text:
            job.description = text
            reference = re.search(r"(?:job|vacancy)\s*(?:ref(?:erence)?|number|no\.?)\s*[:#]?\s*([A-Z0-9][A-Z0-9/._-]{2,})", text, re.I)
            if reference and not job.reference:
                job.reference = reference.group(1)
            job.needs_enrich = False
        else:
            failures += 1
            job.description_error = "Full description unavailable — verify requirements"
        if fetched % 20 == 0:
            log.info("… enriched %d description(s) so far", fetched)
    log.info(
        "Enriched %d description(s); %d could not be fetched", fetched, failures
    )
    return failures


# ---------------------------------------------------------------------------
# Dedup
# ---------------------------------------------------------------------------
def _dedup_key(job: Job) -> str:
    return "|".join((normalize_title_for_dedup(job.title),
                     normalize_text(job.company or ""),
                     normalize_text(job.location or ""),
                     job.deadline_raw or "", job.reference or ""))


def same_vacancy(a: Job, b: Job) -> bool:
    if a.url and b.url and _clean_url(a.url) == _clean_url(b.url):
        return True
    if normalize_title_for_dedup(a.title) != normalize_title_for_dedup(b.title):
        return False
    if not a.company or not b.company or normalize_text(a.company) != normalize_text(b.company):
        return False
    for x, y in ((a.reference, b.reference), (a.location, b.location),
                 (a.deadline_raw, b.deadline_raw)):
        if x and y and normalize_text(x) != normalize_text(y):
            return False
    # With no location, deadline or reference in common, identity is uncertain.
    return any(x and y and normalize_text(x) == normalize_text(y)
               for x, y in ((a.reference, b.reference), (a.location, b.location),
                            (a.deadline_raw, b.deadline_raw)))


def deduplicate(jobs: list[Job]) -> list[Job]:
    """Merge corroborated identities; keep ambiguous same-title vacancies."""
    result = []
    for job in jobs:
        existing = next((j for j in result if same_vacancy(j, job)), None)
        if existing is None:
            job.dedup_key = _dedup_key(job)
            result.append(job)
            continue
        winner, other = (job, existing) if job.priority < existing.priority else (existing, job)
        winner.aliases = sorted(set(winner.aliases + other.aliases + [other.url]))
        winner.also_on = sorted(set(winner.also_on + other.also_on + [other.source]) - {winner.source})
        if not winner.description and other.description:
            winner.description = other.description
        for name in ("company", "location", "deadline_raw", "reference"):
            if not getattr(winner, name):
                setattr(winner, name, getattr(other, name))
        dates = [d for d in (publication_date(winner.published or ""), publication_date(other.published or "")) if d]
        if dates:
            winner.published = min(dates).isoformat()
        winner.dedup_key = _dedup_key(winner)
        result[result.index(existing)] = winner
    return result


_STORED_FIELDS = ("title", "source", "company", "description", "snippet", "location",
                  "region", "priority", "deadline_raw", "published", "reference", "aliases")


def job_from_state(url: str, meta: dict) -> Job:
    values = {name: meta[name] for name in _STORED_FIELDS if name in meta}
    values.setdefault("title", "")
    values.setdefault("source", "Historical listing")
    values["deadline_raw"] = values.get("deadline_raw") or meta.get("deadline")
    job = Job(url=url, **values)
    job.needs_enrich = False
    job.carried = True
    return job


def add_historical_jobs(raw: list[Job], state: dict, observed_urls: set[str] | None = None) -> list[Job]:
    """Keep eligible historical listings for reminders, with availability review."""
    result = list(raw)
    current_urls = {u for j in raw for u in [j.url] + j.aliases} | (observed_urls or set())
    for url, meta in state.items():
        if not isinstance(meta, dict) or not isinstance(meta.get("title"), str):
            continue
        aliases = meta.get("aliases") if isinstance(meta.get("aliases"), list) else []
        if url in current_urls or any(isinstance(u, str) and u in current_urls for u in aliases):
            continue
        try:
            job = job_from_state(url, meta)
            if not any(same_vacancy(job, j) for j in raw):
                result.append(job)
        except (TypeError, ValueError):
            log.warning("Malformed historical vacancy retained but not emailed: %s", url)
    return result


# ---------------------------------------------------------------------------
# Assessment + state
# ---------------------------------------------------------------------------
def filter_and_annotate(
    raw: list[Job], state: dict, today: date
) -> tuple[list[Job], dict[str, int]]:
    matched: list[Job] = []
    counters = {
        "prefiltered": 0,
        "assessed": 0,
        "excluded": 0,
        "expired": 0,
        "included": 0,
    }
    seen_urls: set[str] = set()
    candidates: list[Job] = []

    for job in raw:
        if not job.url.startswith(("https://", "http://")) or not job.title:
            continue
        if job.url in seen_urls:
            continue
        seen_urls.add(job.url)
        ok, reason = prefilter_title(job.title, job.text())
        if not ok:
            counters["prefiltered"] += 1
            log.debug("SKIP title: %s (%s)", job.title[:70], reason)
            continue
        candidates.append(job)

    for job in candidates:
        counters["assessed"] += 1
        assessment = assess(
            job.title,
            job.description,
            snippet=job.snippet,
            location=job.location,
            region=job.region,
            today=today,
        )
        if not assessment.include:
            counters["excluded"] += 1
            log.info(
                "EXCLUDE %s :: %s (%s)",
                job.title[:70],
                "; ".join(assessment.reasons),
                job.source,
            )
            continue

        job.category = assessment.category
        job.review = list(assessment.review)
        if job.description_error:
            job.review.append(job.description_error)
        if job.carried:
            job.review.append("Availability unconfirmed — not returned by the latest scan")
        job.reasons = list(assessment.reasons)
        job.experience = assessment.experience
        job.employment_type = assessment.employment_type
        job.work_mode = assessment.work_mode
        job.exams = assessment.exams
        job.role_hits = assessment.title_hits
        job.field_hits = assessment.field_hits

        deadline = None
        if job.deadline_raw:
            try:
                deadline = parse_iso(job.deadline_raw)
            except (ValueError, TypeError):
                deadline = None
        if deadline is None:
            deadline = parse_deadline(f"{job.title} {job.text()}", today)

        meta = state.get(job.url)
        if not isinstance(meta, dict):
            meta = None
        if meta is None:
            for old_url, old_meta in state.items():
                if not isinstance(old_meta, dict):
                    continue
                try:
                    previous = job_from_state(old_url, old_meta)
                    if old_url in job.aliases or job.url in previous.aliases or same_vacancy(job, previous):
                        meta = old_meta
                        job.aliases = sorted(set(job.aliases + previous.aliases + [old_url]) - {job.url})
                        break
                except (TypeError, ValueError):
                    continue
        if meta:
            try:
                first_seen = parse_iso(meta["first_seen"])
            except (KeyError, ValueError, TypeError):
                first_seen = today
            job.is_new = meta.get("notified_at", "legacy") is None
            if deadline is None and meta.get("deadline"):
                try:
                    deadline = parse_iso(meta["deadline"])
                except (ValueError, TypeError):
                    deadline = None
        else:
            first_seen = today
            job.is_new = True

        if is_expired(deadline, first_seen, today):
            counters["expired"] += 1
            log.info("DROPPED expired/stale: %s", job.title[:70])
            record = dict(meta or {})
            record.update({"first_seen": iso(first_seen), "title": job.title, "source": job.source,
                           "deadline": iso(deadline) if deadline else None,
                           "last_seen": (meta or {}).get("last_seen", iso(first_seen)) if job.carried else iso(today)})
            state[job.url] = record
            continue

        if deadline:
            job.deadline_raw = iso(deadline)
        job.deadline = deadline

        record = dict(meta or {})
        record.update({name: getattr(job, name) for name in _STORED_FIELDS})
        record.update({
            "first_seen": iso(first_seen),
            "last_seen": (meta or {}).get("last_seen", iso(first_seen)) if job.carried else iso(today),
            "category": job.category,
            "deadline": iso(deadline) if deadline else None,
            "dedup_key": _dedup_key(job),
            "notified_at": (meta or {}).get("notified_at", "legacy" if meta else None),
        })
        state[job.url] = record
        counters["included"] += 1
        matched.append(job)

    return matched, counters


def select_recent_jobs(jobs: list[Job], state: dict, today: date) -> list[Job]:
    """Only verified postings within 14 days belong in a digest."""
    recent = []
    for job in jobs:
        if job.source == "ICPAK":
            continue  # Retired feed, including its historical entries.
        meta = state.get(job.url)
        stored = meta.get("published") if isinstance(meta, dict) else None
        dates = [d for d in (publication_date(job.published or "", today), publication_date(stored or "", today)) if d]
        posted = min(dates) if dates else None
        if posted is None:
            # Only labelled posting dates/age labels, never random dates in job duties.
            match = re.search(r"(?:date posted|posted on|published on)\s*:?\s*"
                              r"((?:\d{4}-\d{2}-\d{2})|(?:[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})|(?:\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}))", job.text(), re.I)
            if match:
                posted = publication_date(match[1], today)
        if posted is None:
            log.info("SKIP unverified posting date: %s (%s)", job.title[:70], job.source)
            continue
        age = (today - posted).days
        if not 0 <= age <= FRESHNESS_DAYS:
            log.info("SKIP posting outside %d-day window: %s (%s)", FRESHNESS_DAYS, job.title[:70], posted)
            continue
        job.published = posted.isoformat()
        recent.append(job)
    return recent


def email_attention(stats: dict) -> list[str]:
    """Partial failures stay in logs; only a total outage needs an alert."""
    if stats and all(s.get("error") and not s.get("count") for s in stats.values()):
        return ["The job search could not be completed this time. Please check the workflow run."]
    return []


# ---------------------------------------------------------------------------
# Presentation ordering
# ---------------------------------------------------------------------------
def sort_jobs(jobs: list[Job]) -> list[Job]:
    return sorted(
        jobs,
        key=lambda j: (
            {CATEGORY_PENSIONS: 0, CATEGORY_CORE: 1}.get(j.category, 2),
            not j.is_new,
            j.source,
            j.title.lower(),
        ),
    )


def decide_email(
    matched: list[Job], warnings: list[str], today: date
) -> tuple[bool, str, list[Job], list[Job]]:
    """Return (should_send, subject, new_jobs, closing_soon_jobs).

    An email is sent only when there is something actionable: a new vacancy,
    a deadline within the next three days, or a source failure. An empty
    "nothing found" email is deliberately suppressed.
    """
    new_jobs = [j for j in matched if j.is_new]
    closing = [j for j in matched if is_closing_soon(j.deadline, today)]

    if new_jobs:
        subject = (
            f"[Actuarial Jobs] {len(new_jobs)} new — {today.isoformat()}"
            f" ({len(matched)} total)"
        )
    elif closing:
        subject = f"[Actuarial Jobs] {len(closing)} closing soon — {today.isoformat()}"
    elif warnings:
        subject = f"[Actuarial Jobs] source warnings — {today.isoformat()}"
    else:
        subject = f"[Actuarial Jobs] no new matches — {today.isoformat()}"

    return bool(new_jobs or closing or warnings), subject, new_jobs, closing


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def list_sources() -> int:
    print(f"Automated sources ({len(SOURCE_SPECS)}):")
    for spec in SOURCE_SPECS:
        enrich = "enrich" if spec.needs_enrich else "inline"
        print(f"  - {spec.name:<26} region={spec.region:<14} {enrich}")
    print(f"\nManual-only sources ({len(MANUAL_SOURCES)}):")
    for item in MANUAL_SOURCES:
        print(f"  - {item['name']:<34} {item['url']}")
        print(f"      {item['note']}")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Kenya actuarial job scanner")
    parser.add_argument("--dry-run", action="store_true",
                        help="no email and no state writes; writes digest-preview.html")
    parser.add_argument("--send-now", action="store_true",
                        help="manually send the current digest even without new jobs or reminders")
    parser.add_argument("--write-state", action="store_true",
                        help="with --dry-run, still update state.json")
    parser.add_argument("--no-enrich", action="store_true",
                        help="skip fetching individual job descriptions")
    parser.add_argument("--enrich-limit", type=int, default=120,
                        help="maximum description fetches per run (default 120)")
    parser.add_argument("--list-sources", action="store_true",
                        help="print automated and manual sources, then exit")
    args = parser.parse_args(argv)

    if args.list_sources:
        return list_sources()

    from datetime import datetime
    today = datetime.now(ZoneInfo("Africa/Nairobi")).date()
    log.info("Starting actuarial scan for %s%s", today.isoformat(),
             " (dry-run)" if args.dry_run else "")

    try:
        state = copy.deepcopy(load_state())
    except (ValueError, OSError) as exc:
        log.error("State unavailable; scan stopped without modifying history: %s", exc)
        if not args.dry_run:
            try:
                send_email(f"[Actuarial Jobs] scanner state failure — {today.isoformat()}",
                           build_html([], [f"Scanner stopped: {exc}"], today))
            except Exception:
                log.exception("Could not deliver scanner failure warning")
        return 1
    raw, warnings, stats = collect_jobs()
    log.info("Fetched %d raw listings; %d source warnings", len(raw), len(warnings))

    candidates: list[Job] = []
    seen_urls: set[str] = set()
    for job in raw:
        if job.url in seen_urls:
            continue
        seen_urls.add(job.url)
        ok, _ = prefilter_title(job.title, job.text())
        if ok:
            candidates.append(job)
    log.info("%d candidate(s) after title prefilter", len(candidates))

    # Spend the bounded description budget on likely pension consulting roles first.
    candidates.sort(key=lambda j: not pension_focus(j.title, j.text())[0])
    if not args.no_enrich:
        failures = enrich_descriptions(candidates, args.enrich_limit)
        if failures:
            warnings.append(f"Full descriptions unavailable for {failures} candidate(s); see vacancy review warnings")
    for job in candidates:
        if job.needs_enrich and not job.description_error:
            job.description_error = "Full description not verified — manual review required"

    candidates = deduplicate(candidates)
    candidates = add_historical_jobs(candidates, state, observed_urls={j.url for j in raw})
    candidates = select_recent_jobs(candidates, state, today)
    matched, counters = filter_and_annotate(candidates, state, today)
    matched = sort_jobs(matched)
    log.info(
        "Assessment: %d assessed, %d excluded, %d expired, %d included, %d after dedup",
        counters["assessed"], counters["excluded"], counters["expired"],
        counters["included"], len(matched),
    )

    state = prune_state(state, today)

    attention = email_attention(stats)
    should_email, subject, new_jobs, closing = decide_email(matched, attention, today)

    if args.send_now and not should_email:
        should_email = True
        subject = f"[Actuarial Jobs] current opportunities — {today.isoformat()} ({len(matched)} total)"

    html = build_html(matched, attention, today)

    if args.dry_run:
        log.info("DRY-RUN subject: %s", subject)
        log.info("DRY-RUN would email: %s", should_email)
        for w in warnings:
            log.info("Warning: %s", w)
        for j in matched[:30]:
            tags = []
            if j.is_new:
                tags.append("NEW")
            if is_closing_soon(j.deadline, today):
                tags.append("CLOSING")
            if j.review:
                tags.append("REVIEW")
            log.info(
                "[%s] %s | %s | %s | %s",
                ",".join(tags) or "OPEN", j.category, j.source,
                j.title[:70], j.url,
            )
        if len(matched) > 30:
            log.info("… and %d more", len(matched) - 30)
        PREVIEW_PATH.write_text(html, encoding="utf-8")
        log.info("Wrote %s", PREVIEW_PATH)
        if args.write_state:
            save_state(state)
            log.info("Wrote state.json (%d entries)", len(state))
        else:
            log.info("state.json unchanged (dry-run)")
        return 0

    if not should_email:
        save_state(state)
        log.info("No new vacancies, no deadlines, no failures — email suppressed")
        return 0

    try:
        send_email(subject, html)
    except Exception:  # noqa: BLE001
        log.exception("Email send failed")
        return 1

    for job in matched:
        for url in [job.url] + job.aliases:
            if isinstance(state.get(url), dict):
                state[url]["notified_at"] = iso(today)
    save_state(state)
    log.info("Wrote state.json (%d entries)", len(state))
    log.info("Done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
