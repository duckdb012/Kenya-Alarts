"""Regressions found in the handover review. All checks are offline."""
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch, Mock

import filters
import scanner
import sources
from sources import Job, SourceSpec

TODAY = date(2026, 11, 29)


def job(url='https://example.com/analyst', **kwargs):
    defaults = dict(title='Actuarial Analyst', source='Test', company='Insurer',
                    description='Perform actuarial valuations. One year of experience required.',
                    location='Nairobi', deadline_raw='2026-12-01', published=TODAY.isoformat())
    defaults.update(kwargs)
    return Job(url=url, **defaults)


class FilteringRegressions(unittest.TestCase):
    def test_preference_does_not_leak_between_sentences(self):
        result = filters.assess('Actuarial Analyst', 'Two years of experience required. Python preferred.')
        self.assertFalse(result.include)

    def test_strongest_mandatory_experience_used(self):
        self.assertFalse(filters.assess('Actuarial Analyst',
            'One year of Excel experience required. Three years of insurance experience required.').include)

    def test_optional_minimum_remains_optional(self):
        self.assertTrue(filters.assess('Actuarial Analyst',
            'Minimum three years of experience preferred.').include)

    def test_range_does_not_become_upper_bound_requirement(self):
        for text in ['One to two years of experience required.', '0–2 years required.']:
            self.assertTrue(filters.assess('Actuarial Analyst', text).include)

    def test_company_history_and_degree_duration_ignored(self):
        self.assertEqual(filters.extract_experience(
            'Our firm has 10 years of experience. One year of experience required.').min_years, 1)
        self.assertIsNone(filters.extract_experience('Four year degree in Actuarial Science.').min_years)

    def test_geography_checked_even_on_local_boards(self):
        self.assertFalse(filters.assess('Actuarial Analyst', 'US residents only', region='kenya').include)
        self.assertFalse(filters.assess('Risk Analyst', 'Must reside in Uganda. On-site in Kampala.',
                                       location='Uganda', region='east_africa').include)

    def test_east_africa_remote_needs_kenya_scope(self):
        result = filters.assess('Actuarial Analyst', 'Remote position; candidates based in Kenya eligible.',
                                location='Remote', region='east_africa')
        self.assertTrue(result.include)
        self.assertFalse(any('eligibility unconfirmed' in x for x in result.review))

    def test_global_company_is_not_global_eligibility(self):
        result = filters.assess('Actuarial Analyst', 'We are a global insurer.',
                                location='Remote', region='global_remote')
        self.assertTrue(any('eligibility unconfirmed' in x for x in result.review))

    def test_kenya_work_authorisation_is_not_foreign_restriction(self):
        self.assertTrue(filters.assess('Actuarial Analyst',
            'Must have existing work authorisation in Kenya.', location='Nairobi').include)

    def test_generic_analyst_qualifies_by_responsibilities(self):
        self.assertTrue(filters.assess('Analyst', 'Perform actuarial valuations and pensions modelling.').include)

    def test_accountant_does_not_qualify_by_degree(self):
        self.assertFalse(filters.assess('Accounts Assistant',
            'Bookkeeping and payroll. Degree in Actuarial Science accepted.').include)

    def test_retail_pricing_is_not_actuarial(self):
        self.assertFalse(filters.assess('Pricing Analyst',
            'Analyse retail prices and supermarket promotions.').include)
        self.assertTrue(filters.assess('Pricing Analyst', 'Calculate insurance premiums.').include)

    def test_internship_employment_type_is_rejected(self):
        self.assertFalse(filters.assess('Actuarial Analyst', 'Employment type: Internship').include)


class StateAndNotificationRegressions(unittest.TestCase):
    def test_distinct_locations_deadlines_and_refs_not_merged(self):
        for change in [dict(location='Mombasa'), dict(deadline_raw='2026-12-10'), dict(reference='B')]:
            a, b = job(reference='A'), job('https://example.com/other', **change)
            self.assertEqual(len(scanner.deduplicate([a, b])), 2)

    def test_ambiguous_same_title_and_employer_kept_separate(self):
        a = job(location='', deadline_raw=None)
        b = job('https://example.com/other', location='', deadline_raw=None)
        self.assertEqual(len(scanner.deduplicate([a, b])), 2)

    def test_official_source_wins_and_keeps_alias(self):
        a, b = job(), job('https://insurer.com/role', priority=10, source='Employer')
        result = scanner.deduplicate([a, b])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].url, b.url)
        self.assertIn(a.url, result[0].aliases)

    def test_history_from_other_board_is_not_new(self):
        old = job()
        state = {}
        scanner.filter_and_annotate([old], state, TODAY)
        state[old.url]['notified_at'] = TODAY.isoformat()
        new = job('https://another.com/vacancy')
        matched, _ = scanner.filter_and_annotate([new], state, TODAY)
        self.assertFalse(matched[0].is_new)

    def test_missing_listing_still_has_deadline_reminder_and_warning(self):
        state = {}
        old = job()
        scanner.filter_and_annotate([old], state, TODAY)
        state[old.url]['notified_at'] = TODAY.isoformat()
        historical = scanner.add_historical_jobs([], state)
        matched, _ = scanner.filter_and_annotate(historical, state, TODAY)
        self.assertEqual(len(matched), 1)
        self.assertTrue(matched[0].carried)
        self.assertTrue(scanner.decide_email(matched, [], TODAY)[0])
        self.assertTrue(any('Availability unconfirmed' in x for x in matched[0].review))
        self.assertEqual(state[old.url]['last_seen'], TODAY.isoformat())

    def test_history_does_not_advance_last_seen(self):
        state = {job().url: dict(title='Actuarial Analyst', source='Test',
                  first_seen='2026-11-27', last_seen='2026-11-27', deadline='2026-12-01')}
        scanner.filter_and_annotate(scanner.add_historical_jobs([], state), state, TODAY)
        self.assertEqual(state[job().url]['last_seen'], '2026-11-27')

    def test_historical_excluded_roles_not_emailed(self):
        state = {'https://old.test/a': dict(title='Finance Officer', source='Test',
                  first_seen=TODAY.isoformat(), description='General bookkeeping duties.')}
        matched, _ = scanner.filter_and_annotate(scanner.add_historical_jobs([], state), state, TODAY)
        self.assertEqual(matched, [])

    def test_smtp_failure_preserves_state_for_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'state.json'
            path.write_text('{}')
            with patch.object(scanner, 'STATE_PATH', path), \
                 patch.object(scanner, 'collect_jobs', return_value=([job()], [], {})), \
                 patch.object(scanner, 'send_email', side_effect=RuntimeError('SMTP unavailable')):
                self.assertEqual(scanner.main(['--no-enrich']), 1)
            self.assertEqual(json.loads(path.read_text()), {})

    def test_successful_delivery_marks_notified(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'state.json'
            path.write_text('{}')
            with patch.object(scanner, 'STATE_PATH', path), \
                 patch.object(scanner, 'collect_jobs', return_value=([job()], [], {})), \
                 patch.object(scanner, 'send_email'):
                self.assertEqual(scanner.main(['--no-enrich']), 0)
            self.assertIsNotNone(json.loads(path.read_text())[job().url]['notified_at'])

    def test_rss_summary_does_not_block_enrichment(self):
        candidate = job(description='RSS summary')
        with patch.object(scanner, 'fetch_description', return_value='Full description') as fetch:
            scanner.enrich_descriptions([candidate], 1)
        fetch.assert_called_once()
        self.assertEqual(candidate.description, 'Full description')

    def test_description_failure_is_visible(self):
        candidate = job()
        with patch.object(scanner, 'fetch_description', return_value=''):
            self.assertEqual(scanner.enrich_descriptions([candidate], 1), 1)
        self.assertIn('unavailable', candidate.description_error)

    def test_failed_source_does_not_stop_others(self):
        specs = [SourceSpec('Broken', Mock(side_effect=ValueError('bad response'))),
                 SourceSpec('Good', Mock(return_value=([job()], None)))]
        with patch.object(scanner, 'SOURCE_SPECS', specs):
            jobs, warnings, stats = scanner.collect_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(warnings), 1)
        self.assertIsNone(stats['Good']['error'])


class SourceRegressions(unittest.TestCase):
    def test_url_path_is_preserved(self):
        self.assertEqual(sources._clean_url('https://example.com/role.pdf?utm_source=x'),
                         'https://example.com/role.pdf')

    def test_json_ld_job_posting(self):
        html = '<script type="application/ld+json">'+json.dumps({'@graph':[
            {'@type':'JobPosting', 'title':'Actuarial Analyst', 'url':'/apply/123',
             'description':'<p>Perform valuations</p>', 'employmentType':'FULL_TIME',
             'hiringOrganization':{'name':'Insurer'}, 'validThrough':'2026-12-01T23:59:59Z',
             'identifier':{'value':'ACT-123'}, 'jobLocationType':'TELECOMMUTE',
             'applicantLocationRequirements':{'name':'Kenya'}}]})+'</script>'
        result = sources.structured_jobs(html, 'https://example.com/jobs', 'Official')
        self.assertEqual(result[0].url, 'https://example.com/apply/123')
        self.assertEqual(result[0].reference, 'ACT-123')
        self.assertEqual(result[0].location, 'Remote Kenya')
        self.assertEqual(result[0].deadline_raw, '2026-12-01')

    def test_blocked_source_not_retried(self):
        response = Mock(status_code=403)
        with patch.object(sources, '_session') as session:
            session.return_value.get.return_value = response
            with self.assertRaises(PermissionError):
                sources._get('https://blocked.test')
            self.assertEqual(session.return_value.get.call_count, 1)

    def test_changed_html_not_reported_as_zero_success(self):
        with patch.object(sources, '_get', return_value=Mock(text='<h1>Unexpected page</h1>')):
            jobs, errors = sources._search_pages(['https://test.com'], 'Test', lambda url: '/job/' in url)
        self.assertEqual(jobs, [])
        self.assertTrue(errors)


class SpecialistSourceFixtures(unittest.TestCase):
    """Public listing fragments captured on 2026-11-29; no network required."""
    def test_verified_listing_fragments(self):
        cases = [
            ('task', sources.fetch_task, 'https://www.actuarieskenya.or.ke/careers', 1),
            ('octagon-jobs', sources.fetch_octagon, 'https://www.octagonafrica.com/job-openings/', 5),
            ('jubilee', sources.fetch_jubilee, 'https://jubileeinsurance.com/ke/careers/', 2),
            ('actserv', sources.fetch_actserv, 'https://actserv-africa.com/careers', 0),
            ('zamara', sources.fetch_zamara, 'https://zamaragroup.com/ke/about/careers', 0),
            ('rba', sources.fetch_rba, 'https://recruitment.rba.go.ke/', 0),
            ('cma', sources.fetch_cma, 'https://hrmis.cma.or.ke/Jobpostings/IndexJobPosting', 0),
        ]
        for name, fetcher, url, count in cases:
            with self.subTest(source=name):
                html = (Path(__file__).parent/'fixtures'/f'{name}.html').read_text()
                with patch.object(sources, '_get', return_value=Mock(text=html, url=url)):
                    jobs, error = fetcher()
                self.assertIsNone(error)
                self.assertEqual(len(jobs), count)
                for j in jobs:
                    self.assertEqual(j.company, j.source)
                    self.assertNotIn('More Details', j.title)

    def test_unknown_populated_consultancy_structure_warns(self):
        html = '<h1>Careers</h1><div>New roles are available, login to see jobs</div>'
        with patch.object(sources, '_get', return_value=Mock(text=html, url='https://actserv-africa.com/careers')):
            jobs, error = sources.fetch_actserv()
        self.assertEqual(jobs, [])
        self.assertIn('unrecognised', error)

    def test_rba_populated_dataset_contract(self):
        # Synthetic contract test: empty live page means populated layout is
        # not yet live-verified. Record that distinction in coverage docs.
        html = '<table><thead><tr><th>Job Title</th><th>Deadline</th></tr></thead></table>'
        html += '<script>var dataSet = [[1,"Actuarial Analyst","RBA/01","Permanent",1,"30 November 2026"]];</script>'
        jobs, error = sources.parse_public_portal(html, 'https://recruitment.rba.go.ke/',
                                                  'Retirement Benefits Authority')
        self.assertIsNone(error)
        self.assertEqual(jobs[0].reference, 'RBA/01')
        self.assertEqual(jobs[0].deadline_raw, '2026-11-30')
        self.assertIn('id=RBA%2F01', jobs[0].url)

    def test_cma_populated_table_contract(self):
        html = '<table><tr><th>Job Title</th><th>Application DeadLine</th></tr>'
        html += '<tr><td>Risk Analyst</td><td>Monitor market risk</td><td>November 30, 2026</td>'
        html += '<td><a href="/Jobpostings/Details/123">Details</a></td></tr></table>'
        jobs, error = sources.parse_public_portal(html, 'https://hrmis.cma.or.ke/', 'Capital Markets Authority')
        self.assertIsNone(error)
        self.assertEqual(jobs[0].url, 'https://hrmis.cma.or.ke/Jobpostings/Details/123')
        self.assertEqual(jobs[0].deadline_raw, '2026-11-30')

    def test_portal_missing_table_warns(self):
        jobs, error = sources.parse_public_portal('<h1>Login</h1>', 'https://rba.test/',
                                                  'Retirement Benefits Authority')
        self.assertTrue(error)


class AdditionalSafetyRegressions(unittest.TestCase):
    def test_fetched_now_excluded_title_does_not_resurrect_history(self):
        state = {'https://example.com/old': dict(title='Actuarial Analyst', source='Test',
                   first_seen=TODAY.isoformat(), deadline='2026-12-01')}
        self.assertEqual(scanner.add_historical_jobs([], state, observed_urls=set(state)), [])

    def test_distinct_specialisms_in_parentheses_are_not_merged(self):
        a = job(title='Actuarial Analyst (Life)')
        b = job('https://example.com/general', title='Actuarial Analyst (General Insurance)')
        self.assertEqual(len(scanner.deduplicate([a,b])), 2)

    def test_malformed_optional_fields_do_not_crash(self):
        candidate = job(description=['bad'], location={'bad': True}, deadline_raw=3)
        matched, _ = scanner.filter_and_annotate([candidate], {}, TODAY)
        self.assertEqual(len(matched), 1)
        self.assertTrue(matched[0].review)

    def test_risk_and_investment_credentials_are_surfaced(self):
        candidate = filters.assess('Investment Analyst', 'CFA qualification required.')
        self.assertTrue(candidate.include)
        self.assertIn('CFA', candidate.exams)
        self.assertTrue(any('qualification required' in v for v in candidate.review))

    def test_generic_title_passes_to_description_stage(self):
        self.assertTrue(filters.prefilter_title('Analyst')[0])
        self.assertFalse(filters.assess('Analyst', 'Degree in Actuarial Science accepted. Process payroll.').include)

    def test_deadline_weekday_and_month_first(self):
        for text in ['Apply by Monday, 30 November 2026', 'Closing Date: November 30, 2026']:
            self.assertEqual(filters.parse_deadline(text, TODAY), date(2026, 11, 30))


class DescriptionAndExperienceRegressions(unittest.TestCase):
    def test_report_form_closed_option_does_not_hide_live_description(self):
        html = '<article><h1>Actuarial Analyst</h1><p>Perform actuarial valuations.</p></article>'
        html += '<form><select><option>Job is no longer available</option></select></form>'
        with patch.object(sources, '_get', return_value=Mock(text=html, headers={})):
            self.assertIn('valuations', sources.fetch_description('https://test.com/job'))

    def test_closed_vacancy_is_not_valid_description(self):
        with patch.object(sources, '_get', return_value=Mock(
                text='<main>This job is no longer available</main>', headers={})):
            self.assertEqual(sources.fetch_description('https://test.com/job'), '')

    def test_asset_management_is_not_preferred_modifier(self):
        self.assertFalse(filters.assess('Investment Analyst',
            'Two years of asset management experience required.').include)

    def test_unrelated_comma_clause_does_not_make_experience_optional(self):
        self.assertFalse(filters.assess('Actuarial Analyst',
            'Two years of experience required, Python preferred.').include)


class StructuredMetadataRegressions(unittest.TestCase):
    def test_details_update_location_deadline_and_company(self):
        candidate = job(location='', deadline_raw=None, company=None)
        html = '<script type="application/ld+json">'+json.dumps({
            '@type':'JobPosting', 'title':'Actuarial Analyst', 'description':'Perform valuations',
            'hiringOrganization':[{'name':'CIC Group'}], 'validThrough':'2026-12-01T23:59:59Z',
            'jobLocation':{'address':{'addressCountry':'Uganda'}}})+'</script>'
        with patch.object(sources, '_get', return_value=Mock(text=html, headers={})):
            sources.fetch_description(candidate.url, job=candidate)
        self.assertEqual(candidate.company, 'CIC Group')
        self.assertEqual(candidate.deadline_raw, '2026-12-01')
        self.assertEqual(candidate.location, 'Uganda')
        self.assertFalse(filters.assess(candidate.title, candidate.description,
                                       location=candidate.location, region='east_africa').include)

    def test_applicant_location_restrictions_override_source(self):
        self.assertFalse(filters.assess('Actuarial Analyst', 'Applicant Location: Uganda',
                                       region='kenya').include)


class FinalRuleRegressions(unittest.TestCase):
    def test_generic_insurer_role_needs_relevant_duties(self):
        self.assertFalse(filters.assess('Business Systems Analyst',
            'We are an insurance group. Maintain employee IT accounts and payroll systems.').include)

    def test_short_clearly_unrelated_adjacent_role_is_excluded(self):
        self.assertFalse(filters.assess('Compliance Officer', 'Monitor garment factory safety.').include)

    def test_six_months_included_and_24_months_excluded(self):
        self.assertTrue(filters.assess('Actuarial Analyst', 'Six months of experience required.').include)
        self.assertFalse(filters.assess('Actuarial Analyst', '24 months of experience required.').include)

    def test_valid_empty_feed_is_not_failure(self):
        xml = b'<rss version="2.0"><channel><title>Jobs</title><link>https://test.com</link><description>Jobs</description></channel></rss>'
        with patch.object(sources, '_get', return_value=Mock(content=xml)):
            self.assertEqual(sources._jobs_from_rss('https://test.com/rss', 'Test'), [])

    def test_html_instead_of_feed_is_failure(self):
        with patch.object(sources, '_get', return_value=Mock(content=b'<html><body>Login</body></html>')):
            with self.assertRaises(RuntimeError):
                sources._jobs_from_rss('https://test.com/rss', 'Test')


class FatalStateRegressions(unittest.TestCase):
    def test_corrupt_state_stops_dry_run_without_email(self):
        with patch.object(scanner, 'load_state', side_effect=ValueError('Corrupt JSON')), \
             patch.object(scanner, 'send_email') as send, \
             patch.object(scanner, 'collect_jobs') as collect:
            self.assertEqual(scanner.main(['--dry-run']), 1)
        send.assert_not_called()
        collect.assert_not_called()

    def test_corrupt_state_notifies_without_overwriting(self):
        with patch.object(scanner, 'load_state', side_effect=ValueError('Corrupt JSON')), \
             patch.object(scanner, 'send_email') as send, \
             patch.object(scanner, 'save_state') as save:
            self.assertEqual(scanner.main([]), 1)
        send.assert_called_once()
        save.assert_not_called()


class PrimaryPurposeRegressions(unittest.TestCase):
    def test_office_and_language_roles_do_not_qualify_by_incidental_keywords(self):
        for title in ['Remote Office Assistant', 'Bulgarian Language Specialist - AI Trainer', 'IT Officer']:
            self.assertFalse(filters.assess(title,
                'Support insurance operations and investment research; analyse financial data.').include)

    def test_quantitative_degree_and_duties_can_establish_adjacent_fit(self):
        result = filters.assess('Data Analyst',
            'Build predictive modelling and statistical analysis for public health research. '
            'Bachelor degree in Statistics or Mathematics required. ' * 3)
        self.assertTrue(result.include)


class MalformedHistoryRegressions(unittest.TestCase):
    def test_bad_aliases_and_deadline_do_not_abort_scan(self):
        candidate = job(deadline_raw=None)
        state = {candidate.url: dict(title=candidate.title, source='Test',
                  first_seen=TODAY.isoformat(), deadline=123, aliases=None)}
        historical = scanner.add_historical_jobs([], state)
        matched, _ = scanner.filter_and_annotate(historical, state, TODAY)
        self.assertEqual(len(matched), 1)

    def test_malformed_direct_assessment(self):
        self.assertFalse(filters.assess(None, []).include)
        self.assertTrue(filters.assess('Actuarial Analyst', {'bad': 'value'}).include)


class ExamScopeRegressions(unittest.TestCase):
    def test_required_exam_not_weakened_by_optional_skill(self):
        result = filters.assess('Actuarial Associate', 'Actuarial exams required. Python preferred.')
        self.assertTrue(any('exams required' in r for r in result.review))

    def test_actuarial_papers_surfaced_for_review(self):
        result = filters.assess('Actuarial Associate', 'At least two actuarial papers required.')
        self.assertTrue(any('exams required' in r for r in result.review))


class StaleListingRegressions(unittest.TestCase):
    def test_continuously_listed_stale_job_does_not_reset_as_new(self):
        candidate = job(deadline_raw=None)
        state = {candidate.url: dict(title=candidate.title, source='Test',
                 first_seen='2026-09-01', last_seen='2026-09-01')}
        matched, _ = scanner.filter_and_annotate([candidate], state, TODAY)
        self.assertEqual(matched, [])
        kept = scanner.prune_state(state, TODAY)
        self.assertIn(candidate.url, kept)
        self.assertEqual(kept[candidate.url]['first_seen'], '2026-09-01')


class LiveMatchReviewRegressions(unittest.TestCase):
    def test_parenthesised_experience_number_is_mandatory(self):
        text = 'Minimum of four (4) years’ relevant experience in insurance required. '
        text += 'Communication and teamwork are essential. Sales diploma is an added advantage.'
        self.assertFalse(filters.assess('Actuarial Analyst', text).include)
        self.assertEqual(filters.extract_experience(text).min_years, 4)

    def test_required_experience_with_unrelated_preferred_skill(self):
        self.assertFalse(filters.assess('Actuarial Analyst',
                         'Two years of experience required and Python preferred.').include)

    def test_sales_relationship_role_and_technology_review(self):
        self.assertFalse(filters.assess('Relationship Officer – Strategic Partnership',
            'Generate new business. Actuarial Science degree accepted.').include)
        result = filters.assess('Business Systems Analyst',
            'Analyse underwriting and insurance regulatory reporting systems.')
        self.assertTrue(result.include)
        self.assertTrue(any('academic eligibility' in r for r in result.review))
