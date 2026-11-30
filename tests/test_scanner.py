"""Scanner tests: dedup, state compatibility, email suppression, dry-run safety."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import scanner
from filters import CATEGORY_ADJACENT, CATEGORY_CORE
from sources import Job


def make_job(title="Actuarial Analyst", url="https://example.com/job/1",
             source="Test", company="Acme Insurance", priority=50,
             category=CATEGORY_CORE, is_new=True, deadline=None):
    job = Job(title=title, url=url, source=source, company=company, priority=priority, location="Nairobi")
    job.category = category
    job.is_new = is_new
    job.deadline_raw = deadline
    if deadline:
        job.deadline = date.fromisoformat(deadline)
    return job


class DedupTests(unittest.TestCase):
    def test_same_title_and_company_collapses(self):
        a = make_job(source="MyJobMag", url="https://a/1", priority=50)
        b = make_job(source="BrighterMonday", url="https://b/1", priority=40)
        result = scanner.deduplicate([a, b])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].source, "BrighterMonday")
        self.assertIn("MyJobMag", result[0].also_on)

    def test_employer_source_wins(self):
        board = make_job(source="BrighterMonday", priority=50)
        employer = make_job(source="Madison Insurance", priority=10,
                            url="https://madison/careers/x")
        result = scanner.deduplicate([board, employer])
        self.assertEqual(result[0].source, "Madison Insurance")

    def test_distinct_titles_are_not_merged(self):
        a = make_job(title="Actuarial Analyst")
        b = make_job(title="Senior Actuarial Analyst", url="https://x/2")
        self.assertEqual(len(scanner.deduplicate([a, b])), 2)

    def test_distinct_companies_are_not_merged(self):
        a = make_job(company="Jubilee Insurance")
        b = make_job(company="Britam", url="https://x/2")
        self.assertEqual(len(scanner.deduplicate([a, b])), 2)


class EmailDecisionTests(unittest.TestCase):
    today = date(2026, 8, 1)

    def test_no_email_when_nothing_actionable(self):
        job = make_job(is_new=False)
        send, subject, new, closing = scanner.decide_email([job], [], self.today)
        self.assertFalse(send)
        self.assertIn("no new matches", subject)

    def test_email_for_new_job(self):
        send, subject, new, _ = scanner.decide_email([make_job()], [], self.today)
        self.assertTrue(send)
        self.assertIn("1 new", subject)

    def test_email_for_closing_soon(self):
        job = make_job(is_new=False, deadline=(self.today + timedelta(days=2)).isoformat())
        send, subject, new, closing = scanner.decide_email([job], [], self.today)
        self.assertTrue(send)
        self.assertIn("closing soon", subject)
        self.assertEqual(len(closing), 1)

    def test_email_for_failure_even_without_jobs(self):
        send, subject, _, _ = scanner.decide_email([], ["⚠️ X failed"], self.today)
        self.assertTrue(send)
        self.assertIn("source warnings", subject)

    def test_empty_and_no_failures_is_suppressed(self):
        send, _, _, _ = scanner.decide_email([], [], self.today)
        self.assertFalse(send)


class StateCompatibilityTests(unittest.TestCase):
    def test_old_schema_entries_load(self):
        old = {
            "https://example.com/old": {
                "deadline": "2026-08-10",
                "first_seen": "2026-08-01",
                "last_seen": "2026-08-01",
                "source": "MyJobMag",
                "title": "Finance Intern",
            }
        }
        # No exception, and the entry survives a prune on the same day.
        pruned = scanner.prune_state(dict(old), date(2026, 8, 5))
        self.assertIn("https://example.com/old", pruned)

    def test_corrupt_state_file_is_preserved(self):
        tmp = Path(tempfile.mkdtemp()) / "state.json"
        tmp.write_text("{not valid json", encoding="utf-8")
        with mock.patch.object(scanner, "STATE_PATH", tmp):
            with self.assertRaises(ValueError):
                scanner.load_state()

    def test_prune_drops_old_entries(self):
        state = {
            "a": {"first_seen": "2026-01-01"},
            "b": {"first_seen": "2026-08-01"},
        }
        pruned = scanner.prune_state(state, date(2026, 8, 5))
        self.assertNotIn("a", pruned)
        self.assertIn("b", pruned)

    def test_previously_stored_excluded_job_does_not_return(self):
        state = {
            "https://example.com/finance": {
                "first_seen": "2026-08-01",
                "source": "MyJobMag",
                "title": "Finance Officer",
                "deadline": None,
            }
        }
        raw = [
            Job(
                title="Finance Officer",
                url="https://example.com/finance",
                source="MyJobMag",
                description="General accounting duties",
            )
        ]
        matched, counters = scanner.filter_and_annotate(raw, state, date(2026, 8, 5))
        self.assertEqual(matched, [])
        self.assertEqual(counters["prefiltered"] + counters["excluded"], 1)

    def test_expired_vacancy_is_dropped(self):
        state = {
            "https://example.com/old-job": {
                "first_seen": "2026-07-01",
                "source": "MyJobMag",
                "title": "Actuarial Analyst",
                "deadline": None,
            }
        }
        raw = [
            Job(
                title="Actuarial Analyst",
                url="https://example.com/old-job",
                source="MyJobMag",
                description="Support actuarial valuations and reporting. " * 10,
            )
        ]
        matched, counters = scanner.filter_and_annotate(raw, state, date(2026, 8, 5))
        self.assertEqual(matched, [])
        self.assertEqual(counters["expired"], 1)

    def test_malformed_job_does_not_crash(self):
        raw = [Job(title="Actuarial Analyst", url="", source="", company=None)]
        matched, _ = scanner.filter_and_annotate(raw, {}, date(2026, 8, 5))
        self.assertEqual(matched, [])


class DryRunTests(unittest.TestCase):
    def test_dry_run_does_not_write_state_or_send(self):
        tmp = Path(tempfile.mkdtemp())
        state_path = tmp / "state.json"
        state_path.write_text('{"keep": {"first_seen": "2026-08-01"}}', encoding="utf-8")
        before = state_path.read_text(encoding="utf-8")

        job = Job(title="Actuarial Analyst", url="https://example.com/new",
                  source="Test", description="One year of experience required.", published=date.today().isoformat())

        with mock.patch.object(scanner, "STATE_PATH", state_path), \
             mock.patch.object(scanner, "PREVIEW_PATH", tmp / "preview.html"), \
             mock.patch.object(scanner, "collect_jobs",
                               return_value=([job], [], {"Test": {"count": 1, "error": None}})), \
             mock.patch.object(scanner, "send_email") as send:
            rc = scanner.main(["--dry-run", "--no-enrich"])

        self.assertEqual(rc, 0)
        send.assert_not_called()
        self.assertEqual(state_path.read_text(encoding="utf-8"), before)
        self.assertTrue((tmp / "preview.html").exists())

    def test_dry_run_write_state_is_opt_in(self):
        tmp = Path(tempfile.mkdtemp())
        state_path = tmp / "state.json"
        state_path.write_text("{}", encoding="utf-8")

        job = Job(title="Actuarial Analyst", url="https://example.com/new",
                  source="Test", description="One year of experience required.", published=date.today().isoformat())

        with mock.patch.object(scanner, "STATE_PATH", state_path), \
             mock.patch.object(scanner, "PREVIEW_PATH", tmp / "preview.html"), \
             mock.patch.object(scanner, "collect_jobs",
                               return_value=([job], [], {"Test": {"count": 1, "error": None}})), \
             mock.patch.object(scanner, "send_email") as send:
            rc = scanner.main(["--dry-run", "--write-state", "--no-enrich"])

        self.assertEqual(rc, 0)
        send.assert_not_called()
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertIn("https://example.com/new", saved)


if __name__ == "__main__":
    unittest.main()
