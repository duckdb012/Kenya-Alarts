"""HTML email composition + Gmail SMTP send.

Presentation is intentionally close to the original digest: grouped by source,
compact list, inline styles. New in this version:

* three sections — Pensions Consulting, Other Actuarial, then Actuarial-Adjacent;
* per-vacancy metadata (location, work mode, experience, employment type,
  deadline, exams) with "Not specified" fallbacks;
* a "closing soon" badge;
* a review block for vacancies that need a manual eligibility check.
"""

from __future__ import annotations

import html
import logging
import os
import smtplib
from datetime import date
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional

from filters import CATEGORY_CORE, CATEGORY_PENSIONS, days_until, is_closing_soon
from sources import LINKEDIN_MANUAL_URL, Job

log = logging.getLogger("scanner.emailer")

_NA = "Not specified"


def _esc(s: Optional[str]) -> str:
    return html.escape(s or "")


def _value(s: Optional[str]) -> str:
    return _esc(s) if s else _NA


def _meta_line(job: Job, today: date) -> str:
    bits = [
        f"Location: {_value(job.location)}",
        f"Mode: {_value(job.work_mode)}",
        f"Type: {_value(job.employment_type)}",
        f"Experience: {_value(job.experience)}",
    ]
    if job.deadline:
        remaining = days_until(job.deadline, today)
        suffix = ""
        if remaining is not None and 0 <= remaining <= 3:
            suffix = f" ⏰ {remaining} day(s) left"
        bits.append(f"Deadline: {_esc(job.deadline_raw)}{suffix}")
    else:
        bits.append(f"Deadline: {_NA}")
    bits.append(f"Exams: {_value(job.exams)}")
    return " · ".join(bits)


def _render_job(job: Job, today: date) -> str:
    badges: list[str] = []
    if job.is_new:
        badges.append("🆕 New")
    else:
        badges.append("⏳ Availability unconfirmed" if job.carried else "⏳ Listed again")
    if job.deadline and is_closing_soon(job.deadline, today):
        badges.append("⏰ Closing soon")
    if job.review:
        badges.append("🔎 Review")

    company = f" · {_value(job.company)}"
    sources = _esc(job.source)
    if job.also_on:
        sources += " (also on " + _esc(", ".join(job.also_on)) + ")"

    review_html = ""
    if job.review:
        review_html = (
            "<div style='margin-top:4px;padding:6px 8px;background:#f4f7ff;"
            "border-left:3px solid #7a9cf5;font-size:12px;color:#334'>"
            "<strong>Review:</strong> " + _esc("; ".join(job.review)) + "</div>"
        )

    return (
        "<li style='margin-bottom:14px'>"
        f"<a href='{_esc(job.url)}' style='color:#0b57d0;font-weight:600'>"
        f"{_esc(job.title)}</a>{company}<br>"
        f"<span style='color:#555;font-size:13px'>{' · '.join(badges)} · "
        f"{sources}</span><br>"
        f"<span style='color:#666;font-size:12px'>{_meta_line(job, today)}</span>"
        f"{review_html}"
        "</li>"
    )


def _render_section(title: str, jobs: list[Job], today: date) -> list[str]:
    if not jobs:
        return []
    parts = [
        f"<h2 style='font-size:18px;margin:22px 0 6px;color:#0f3d2e'>{_esc(title)}</h2>"
    ]
    by_source: dict[str, list[Job]] = {}
    for job in jobs:
        by_source.setdefault(job.source, []).append(job)
    for source, items in by_source.items():
        parts.append(
            "<h3 style='font-size:15px;border-bottom:1px solid #ddd;"
            f"padding-bottom:3px;margin:14px 0 6px'>{_esc(source)}</h3>"
        )
        parts.append("<ul style='padding-left:18px;margin:0'>")
        parts.extend(_render_job(job, today) for job in items)
        parts.append("</ul>")
    return parts


def build_html(jobs: list[Job], warnings: list[str], today: date) -> str:
    new_count = sum(1 for j in jobs if j.is_new)
    open_count = len(jobs) - new_count
    closing = sum(1 for job in jobs if is_closing_soon(job.deadline, today))

    pensions = [j for j in jobs if j.category == CATEGORY_PENSIONS]
    core = [j for j in jobs if j.category == CATEGORY_CORE]
    adjacent = [j for j in jobs if j.category not in (CATEGORY_CORE, CATEGORY_PENSIONS)]

    parts: list[str] = [
        "<!DOCTYPE html><html><body style='font-family:Georgia,serif;color:#1a1a1a;"
        "line-height:1.45;max-width:760px;margin:0 auto;padding:16px'>",
        "<h1 style='font-size:22px;margin:0 0 4px'>Pensions Consulting &amp; "
        "Actuarial Jobs</h1>",
        f"<p style='margin:0 0 14px;color:#444'>"
        f"{_esc(today.strftime('%A, %d %B %Y'))} · "
        f"<strong>{len(jobs)}</strong> match(es) "
        f"(🆕 {new_count} new · ⏳ {open_count} previously found"
        f"{f' · ⏰ {closing} closing soon' if closing else ''})</p>",
    ]

    if warnings:
        parts.append(
            "<div style='background:#fff8e6;border-left:4px solid #e6a800;"
            "padding:8px 12px;margin:0 0 16px'>"
            "<strong>Source warnings</strong>"
            "<ul style='margin:6px 0 0 18px;padding:0'>"
        )
        parts.extend(f"<li>{_esc(w)}</li>" for w in warnings)
        parts.append("</ul></div>")

    if not jobs:
        parts.append(
            "<p>No qualifying vacancies were confirmed. See source warnings above.</p>"
            if warnings else
            "<p>No qualifying vacancies today. The scanner ran successfully — "
            "you will only receive an email when there is something new, a "
            "deadline is approaching, or a source needs attention.</p>"
        )
    else:
        parts.extend(_render_section("Pensions Consulting", pensions, today))
        parts.extend(_render_section("Other Actuarial", core, today))
        parts.extend(_render_section("Actuarial-Adjacent", adjacent, today))

    parts.append(
        "<hr style='border:none;border-top:1px solid #ddd;margin:24px 0 12px'>"
        "<p style='font-size:14px'><strong>LinkedIn (manual check)</strong><br>"
        "Not scraped (ToS). Open this pre-filled search for pensions consulting / actuarial / "
        "risk / investment roles in Kenya:<br>"
        f"<a href='{_esc(LINKEDIN_MANUAL_URL)}'>{_esc(LINKEDIN_MANUAL_URL)}</a></p>"
        "<p style='font-size:12px;color:#888'>Sent by kenya-job-agent · "
        "GitHub Actions · Mon/Wed/Fri</p>"
        "</body></html>"
    )
    return "\n".join(parts)


def send_email(subject: str, html_body: str) -> None:
    user = os.environ.get("EMAIL_USER", "").strip()
    password = os.environ.get("EMAIL_PASS", "").strip()
    to_addr = os.environ.get("EMAIL_TO", user).strip()

    if not user or not password or not to_addr:
        raise RuntimeError(
            "Missing EMAIL_USER / EMAIL_PASS / EMAIL_TO environment variables"
        )

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    log.info("Sending email via Gmail SMTP to %s", to_addr)
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=60) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(user, password)
        server.sendmail(user, [to_addr], msg.as_string())
    log.info("Email sent")
