"""Pensions consulting priority and pension-administration boundaries."""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import filters
import scanner
import sources
from emailer import build_html
from filters import CATEGORY_PENSIONS, CATEGORY_CORE, CATEGORY_ADJACENT, assess
from sources import Job

TODAY = date(2026, 11, 29)


class PensionFocusTests(unittest.TestCase):
    def test_consulting_titles_have_first_priority(self):
        for title in ['Pensions Consultant', 'Pension Valuation Analyst', 'Pensions Actuarial Assistant',
                      'Retirement Benefits Consultant', 'Defined-Benefit Analyst']:
            with self.subTest(title=title):
                result = assess(title, 'One year of experience required.')
                self.assertTrue(result.include)
                self.assertEqual(result.category, CATEGORY_PENSIONS)

    def test_valuations_promote_generic_actuarial_title(self):
        result = assess('Actuarial Analyst', 'Perform actuarial valuations of defined benefit pension schemes.')
        self.assertTrue(result.include)
        self.assertEqual(result.category, CATEGORY_PENSIONS)

    def test_employee_benefits_valuation_and_ias19(self):
        result = assess('Employee Benefits Analyst', 'Prepare IAS 19 employee benefits valuations and funding advice.')
        self.assertTrue(result.include)
        self.assertEqual(result.category, CATEGORY_PENSIONS)

    def test_pension_investment_consulting_is_prioritised(self):
        result = assess('Investment Consultant',
            'Advise trustees of pension funds on investment strategy, asset allocation and asset-liability management.')
        self.assertTrue(result.include)
        self.assertEqual(result.category, CATEGORY_PENSIONS)

    def test_other_fields_remain_available(self):
        for title, category in [('Pricing Analyst', CATEGORY_CORE), ('Actuarial Analyst', CATEGORY_CORE),
                                ('Risk Analyst', CATEGORY_ADJACENT), ('Investment Analyst', CATEGORY_ADJACENT)]:
            with self.subTest(title=title):
                result = assess(title, 'Analyse insurance premiums and market risk.')
                self.assertTrue(result.include)
                self.assertEqual(result.category, category)

    def test_pension_administration_titles_are_excluded(self):
        for title in ['Pension Administrator', 'Pensions Administration Officer', 'Pension Support Assistant',
                      'Pensions Operations Officer', 'Pension Member Services Assistant']:
            with self.subTest(title=title):
                self.assertFalse(assess(title, 'Actuarial Science degree accepted.').include)

    def test_admin_duties_override_analyst_or_consultant_title(self):
        for title in ['Pensions Analyst', 'Pensions Consultant']:
            result = assess(title, 'Maintain member records, process contributions and process benefit payments.')
            self.assertFalse(result.include)
            self.assertIn('routine pension administration', result.reasons[0])

    def test_supplying_data_to_consultants_does_not_qualify(self):
        descriptions = [
            'Maintain member records. Provide data for actuarial valuations.',
            'Process contributions. Liaise with external consultants on pension valuations.',
            'Maintain member records. Prepare data for actuarial valuations.',
        ]
        for text in descriptions:
            with self.subTest(text=text):
                self.assertFalse(assess('Pension Administrator', text).include)

    def test_mixed_role_requires_substantive_consulting_review(self):
        result = assess('Pension Administrator',
            'Maintain member records. Perform actuarial valuations of defined benefit schemes and advise trustees.')
        self.assertTrue(result.include)
        self.assertEqual(result.category, CATEGORY_PENSIONS)
        self.assertTrue(any('substantial responsibility' in r for r in result.review))

    def test_unspecified_pensions_analyst_requires_scope_review(self):
        result = assess('Pensions Analyst')
        self.assertTrue(result.include)
        self.assertEqual(result.category, CATEGORY_PENSIONS)
        self.assertTrue(any('consulting scope unconfirmed' in r for r in result.review))

    def test_company_pension_products_do_not_promote_insurance_role(self):
        result = assess('Actuarial Analyst',
            'Our insurer offers pensions and life insurance. Responsibilities: Calculate motor insurance premiums.')
        self.assertEqual(result.category, CATEGORY_CORE)

    def test_employer_name_does_not_establish_pension_priority(self):
        result = assess('Actuarial Analyst at Acme Pensions', 'Calculate insurance reserves.')
        self.assertEqual(result.category, CATEGORY_CORE)

    def test_experience_seniority_and_geography_still_apply(self):
        cases = [('Senior Pensions Consultant', 'One year required', {}),
                 ('Pensions Consultant', 'Minimum two years required', {}),
                 ('Pensions Consultant', 'US residents only', {'region': 'global_remote'}),
                 ('Pensions Intern', '', {})]
        for title, text, kwargs in cases:
            self.assertFalse(assess(title, text, **kwargs).include)


class PensionIntegrationTests(unittest.TestCase):
    def test_pension_section_comes_before_new_other_jobs(self):
        pension = Job('Pensions Consultant', 'https://example.com/pensions', 'Test', category=CATEGORY_PENSIONS)
        core = Job('Actuarial Analyst', 'https://example.com/core', 'Test', category=CATEGORY_CORE, is_new=True)
        adjacent = Job('Risk Analyst', 'https://example.com/risk', 'Test', category=CATEGORY_ADJACENT, is_new=True)
        self.assertEqual(scanner.sort_jobs([adjacent, core, pension]), [pension, core, adjacent])
        html = build_html([adjacent, core, pension], [], TODAY)
        self.assertLess(html.index('>Pensions Consulting<'), html.index('>Other Actuarial<'))
        self.assertLess(html.index('>Other Actuarial<'), html.index('>Actuarial-Adjacent<'))
        self.assertEqual(html.count('https://example.com/pensions'), 1)

    def test_historical_admin_is_removed_and_consulting_recategorised(self):
        state = {'https://example.com/admin': {'title': 'Pension Administrator', 'source': 'Test',
                    'category': 'core', 'first_seen': TODAY.isoformat()},
                 'https://example.com/consulting': {'title': 'Pensions Consultant', 'source': 'Test',
                    'category': 'core', 'first_seen': TODAY.isoformat()}}
        matched, _ = scanner.filter_and_annotate(scanner.add_historical_jobs([], state), state, TODAY)
        self.assertEqual([j.title for j in matched], ['Pensions Consultant'])
        self.assertEqual(matched[0].category, CATEGORY_PENSIONS)
        self.assertIn('https://example.com/admin', state)

    def test_enrichment_budget_is_spent_on_pension_consulting_first(self):
        other = Job('Actuarial Analyst', 'https://example.com/core', 'Test', published=TODAY.isoformat())
        pension = Job('Pension Valuation Analyst', 'https://example.com/pension', 'Test', published=TODAY.isoformat())
        captured = []
        def enrich(jobs, limit):
            captured.extend(j.title for j in jobs[:limit])
            return 0
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(scanner, 'STATE_PATH', Path(tmp)/'state.json'), \
             patch.object(scanner, 'PREVIEW_PATH', Path(tmp)/'preview.html'), \
             patch.object(scanner, 'collect_jobs', return_value=([other, pension], [], {})), \
             patch.object(scanner, 'enrich_descriptions', side_effect=enrich), \
             patch.object(scanner, 'send_email') as send, \
             patch.object(scanner, 'save_state') as save:
            self.assertEqual(scanner.main(['--dry-run', '--enrich-limit', '1']), 0)
        self.assertEqual(captured, ['Pension Valuation Analyst'])
        send.assert_not_called()
        save.assert_not_called()

    def test_search_queries_start_with_pensions(self):
        for fetcher in [sources.fetch_myjobmag, sources.fetch_brightermonday, sources.fetch_brightermonday_uganda]:
            with self.subTest(source=fetcher.__name__), \
                 patch.object(sources, '_search_pages', return_value=([], [])) as search:
                fetcher()
                urls = search.call_args.args[0]
                query_urls = [u for u in urls if '?q=' in u]
                self.assertIn('q=pensions', query_urls[0])


class PensionPrimaryPurposeTests(unittest.TestCase):
    def test_company_intro_does_not_promote_unrelated_valuations(self):
        result = assess('Actuarial Analyst',
            'We sell pensions and motor insurance. Perform actuarial valuations of motor insurance liabilities.')
        self.assertTrue(result.include)
        self.assertEqual(result.category, CATEGORY_CORE)

    def test_pension_consultant_product_sales_are_excluded(self):
        result = assess('Pensions Consultant', 'Sell pension products and achieve monthly sales targets.')
        self.assertFalse(result.include)
        self.assertIn('sales/business development', result.reasons[0])
