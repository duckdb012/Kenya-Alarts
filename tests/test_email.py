"""Email rendering and schedule configuration tests."""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from pathlib import Path

from emailer import build_html
from filters import CATEGORY_ADJACENT, CATEGORY_CORE
from sources import Job

ROOT = Path(__file__).resolve().parents[1]


def job(**kwargs):
    defaults = dict(
        title="Actuarial Analyst",
        url="https://example.com/job",
        source="MyJobMag",
        company="Jubilee Insurance",
        category=CATEGORY_CORE,
        location="Nairobi",
        work_mode="On-site",
        employment_type="Full-time",
        experience="1+",
        exams="Not specified",
        is_new=True,
    )
    defaults.update(kwargs)
    j = Job(title=defaults["title"], url=defaults["url"], source=defaults["source"])
    for key, value in defaults.items():
        setattr(j, key, value)
    if defaults.get("deadline_raw"):
        j.deadline = date.fromisoformat(defaults["deadline_raw"])
    return j


class EmailRenderingTests(unittest.TestCase):
    today = date(2026, 8, 1)

    def test_empty_digest_does_not_pretend_there_are_jobs(self):
        html = build_html([], [], self.today)
        self.assertIn("No new qualifying vacancies posted within the last 14 days", html)

    def test_core_section_precedes_adjacent(self):
        core = job()
        adjacent = job(title="Risk Analyst", url="https://example.com/risk",
                       category=CATEGORY_ADJACENT)
        html = build_html([adjacent, core], [], self.today)
        self.assertLess(html.index(">Other Actuarial<"), html.index(">Actuarial-Adjacent<"))

    def test_missing_fields_render_as_not_specified(self):
        j = job(location="", work_mode="", employment_type="", experience="", exams="")
        html = build_html([j], [], self.today)
        self.assertIn("Not specified", html)

    def test_review_warning_rendered(self):
        j = job(review=["remote eligibility unconfirmed"])
        html = build_html([j], [], self.today)
        self.assertIn("Review:", html)
        self.assertIn("remote eligibility unconfirmed", html)

    def test_closing_soon_badge(self):
        deadline = (self.today + timedelta(days=1)).isoformat()
        j = job(deadline_raw=deadline)
        html = build_html([j], [], self.today)
        self.assertIn("Closing soon", html)

    def test_technical_warnings_are_not_rendered(self):
        html = build_html([], ["⚠️ Fuzu scan failed — 403"], self.today)
        self.assertNotIn("Source warnings", html)
        self.assertNotIn("Fuzu scan failed", html)
        self.assertNotIn("403", html)

    def test_html_is_escaped(self):
        j = job(title="<script>alert(1)</script> Actuarial Analyst")
        html = build_html([j], [], self.today)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_also_on_sources_rendered(self):
        j = job(also_on=["BrighterMonday"])
        html = build_html([j], [], self.today)
        self.assertIn("also on BrighterMonday", html)


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.workflow = (ROOT / ".github" / "workflows" / "daily-scan.yml").read_text(
            encoding="utf-8"
        )

    def test_cron_is_monday_wednesday_friday(self):
        self.assertIn('cron: "0 6 * * 1,3,5"', self.workflow)

    def test_manual_dispatch_retained(self):
        self.assertIn("workflow_dispatch", self.workflow)

    def test_no_daily_cron(self):
        self.assertNotIn('cron: "0 6 * * *"', self.workflow)

    def test_tests_run_in_ci(self):
        self.assertIn("unittest discover", self.workflow)


if __name__ == "__main__":
    unittest.main()
