"""Only recent, dated vacancies; quiet digests when individual sources fail."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import scanner
import sources
from filters import publication_date
from emailer import build_html
from sources import Job

TODAY = date(2026, 11, 29)


def vacancy(published=None, **kw):
    return Job('Pensions Consultant', kw.pop('url', 'https://example.com/job'), kw.pop('source', 'Test'),
               company='Consultancy', location='Nairobi', published=published,
               description='Perform pension valuations.', **kw)


class PostingDateTests(TestCase):
    def test_formats(self):
        for value in ['2026-11-29', '2026-11-29T06:00:00Z', 'Sun, 29 Nov 2026 06:00:00 GMT',
                      'November 29, 2026', '29 November 2026', 'today', 'posted today', '2 hours ago']:
            with self.subTest(value=value):
                self.assertEqual(publication_date(value, TODAY), TODAY)
        self.assertEqual(publication_date('2 weeks ago', TODAY), TODAY-timedelta(days=14))
        self.assertEqual(publication_date('yesterday', TODAY), TODAY-timedelta(days=1))

    def test_unix_seconds_and_milliseconds(self):
        from datetime import datetime, timezone
        ts = int(datetime(2026, 11, 29, 6, tzinfo=timezone.utc).timestamp())
        for value in [str(ts), str(ts*1000)]:
            self.assertEqual(publication_date(value, TODAY), TODAY)

    def test_missing_year_malformed_and_unknown_are_not_guessed(self):
        for value in ['', None, 'Not specified', 'November 29', '2026-02-31', 'unknown', {}]:
            self.assertIsNone(publication_date(value, TODAY))

    def test_only_zero_to_fourteen_days_inclusive(self):
        for age, expected in [(-1, 0), (0, 1), (13, 1), (14, 1), (15, 0), (60, 0)]:
            with self.subTest(age=age):
                result = scanner.select_recent_jobs([vacancy((TODAY-timedelta(days=age)).isoformat())], {}, TODAY)
                self.assertEqual(len(result), expected)

    def test_future_deadline_does_not_override_old_posting(self):
        result = scanner.select_recent_jobs([vacancy('2026-10-01', deadline_raw='2027-01-01')], {}, TODAY)
        self.assertEqual(result, [])

    def test_new_discovery_does_not_make_undated_job_fresh(self):
        candidate = vacancy()
        state = {candidate.url: {'first_seen': TODAY.isoformat()}}
        self.assertEqual(scanner.select_recent_jobs([candidate], state, TODAY), [])

    def test_historical_posting_date_is_used(self):
        candidate = vacancy()
        state = {candidate.url: {'published': '2026-11-20', 'first_seen': TODAY.isoformat()}}
        self.assertEqual(len(scanner.select_recent_jobs([candidate], state, TODAY)), 1)

    def test_existing_original_date_cannot_be_reset_by_relisting(self):
        candidate = vacancy(TODAY.isoformat())
        state = {candidate.url: {'published': '2026-10-01'}}
        self.assertEqual(scanner.select_recent_jobs([candidate], state, TODAY), [])

    def test_dedup_uses_earliest_publication(self):
        a = vacancy('2026-10-01')
        b = vacancy('2026-11-29', url='https://other.test/job')
        result = scanner.deduplicate([a, b])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].published, '2026-10-01')
        self.assertEqual(scanner.select_recent_jobs(result, {}, TODAY), [])

    def test_labelled_posting_date_can_be_used(self):
        candidate = vacancy()
        candidate.description = 'Posted on: November 20, 2026 Apply by December 20, 2026'
        self.assertEqual(len(scanner.select_recent_jobs([candidate], {}, TODAY)), 1)

    def test_deadline_is_not_used_as_posting_date(self):
        candidate = vacancy()
        candidate.description = 'Deadline: November 30, 2026'
        self.assertEqual(scanner.select_recent_jobs([candidate], {}, TODAY), [])


class QuietDigestTests(TestCase):
    def test_icpak_is_not_scanned_or_emailed_from_history(self):
        self.assertNotIn('ICPAK', [s.name for s in sources.SOURCE_SPECS])
        self.assertEqual(scanner.select_recent_jobs([vacancy('2026-11-29', source='ICPAK')], {}, TODAY), [])

    def test_raw_exceptions_are_never_in_email(self):
        html = build_html([vacancy('2026-11-29')], ['HTTPSConnectionPool timeout memory 0xABC HTTP 403'], TODAY)
        for raw in ['HTTPSConnectionPool', '0xABC', '403', 'Source warnings']:
            self.assertNotIn(raw, html)

    def test_posted_date_is_visible(self):
        self.assertIn('Posted: 2026-11-29', build_html([vacancy('2026-11-29')], [], TODAY))

    def test_empty_pension_search_is_successful(self):
        for text in ['No jobs found', 'No results found', 'Sorry, we could not find matching jobs']:
            with patch.object(sources, '_get', return_value=Mock(text=f'<main>{text}</main>')):
                jobs, errors = sources._search_pages(['https://test/jobs'], 'Test', lambda u: '/job/' in u)
            self.assertEqual((jobs, errors), ([], []))

    def test_partial_outage_is_not_email_attention(self):
        self.assertEqual(scanner.email_attention({'A': {'count': 0, 'error': 'timeout'},
                                                  'B': {'count': 0, 'error': None}}), [])

    def test_total_outage_has_friendly_attention(self):
        result = scanner.email_attention({'A': {'count': 0, 'error': 'HTTP 403'}})
        self.assertTrue(result)
        self.assertNotIn('403', result[0])

    def test_partial_failure_does_not_send_empty_email(self):
        with TemporaryDirectory() as tmp, patch.object(scanner, 'STATE_PATH', Path(tmp)/'state.json'), \
             patch.object(scanner, 'collect_jobs', return_value=([], ['timeout'],
                 {'A': {'count': 0, 'error': 'timeout'}, 'B': {'count': 0, 'error': None}})), \
             patch.object(scanner, 'send_email') as send:
            self.assertEqual(scanner.main(['--no-enrich']), 0)
        send.assert_not_called()


class ManualEmailTests(TestCase):
    def test_send_now_overrides_suppression_but_dry_run_stays_safe(self):
        import json
        from datetime import datetime
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo('Africa/Nairobi')).date().isoformat()
        for args, expected_calls in [(['--no-enrich'], 0), (['--no-enrich', '--send-now'], 1),
                                     (['--dry-run', '--no-enrich', '--send-now'], 0)]:
            with self.subTest(args=args), TemporaryDirectory() as tmp:
                candidate = vacancy(today)
                state_path = Path(tmp)/'state.json'
                initial = json.dumps({candidate.url: {'title': candidate.title, 'source': 'Test',
                                     'first_seen': today, 'published': today, 'notified_at': today}})
                state_path.write_text(initial)
                with patch.object(scanner, 'STATE_PATH', state_path), \
                     patch.object(scanner, 'PREVIEW_PATH', Path(tmp)/'preview.html'), \
                     patch.object(scanner, 'collect_jobs', return_value=([candidate], [], {})), \
                     patch.object(scanner, 'send_email') as send:
                    self.assertEqual(scanner.main(args), 0)
                self.assertEqual(send.call_count, expected_calls)
                if '--dry-run' in args:
                    self.assertEqual(state_path.read_text(), initial)
