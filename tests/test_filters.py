"""Rule-engine tests: the required inclusion/exclusion matrix plus the
experience, geography and qualification extractors."""

from __future__ import annotations

import unittest
from datetime import date

from filters import (
    CATEGORY_ADJACENT,
    CATEGORY_CORE,
    CATEGORY_PENSIONS,
    assess,
    extract_experience,
    extract_qualifications,
    is_closing_soon,
    parse_deadline,
    prefilter_title,
)


class RequiredMatrixTests(unittest.TestCase):
    """The exact table from the specification."""

    CASES = [
        # (title, description, kwargs, expected_include, expected_category)
        ("Actuarial Analyst", "", {}, True, CATEGORY_CORE),
        ("Junior Actuarial Analyst", "", {}, True, CATEGORY_CORE),
        ("Actuarial Assistant", "", {}, True, CATEGORY_CORE),
        ("Pensions Consultant", "One year of experience required", {}, True, CATEGORY_PENSIONS),
        ("Risk and Compliance Officer", "Degree in Actuarial Science accepted", {}, True, CATEGORY_ADJACENT),
        ("Investment Analyst", "No experience required", {}, True, CATEGORY_ADJACENT),
        ("Underwriting Assistant", "", {}, True, CATEGORY_ADJACENT),
        ("Quantitative Analyst", "1 year required", {}, True, CATEGORY_ADJACENT),
        ("Actuarial Officer", "Professional actuarial exams preferred", {}, True, CATEGORY_CORE),
        ("Actuarial Associate", "Professional actuarial exams required", {}, True, CATEGORY_CORE),
        ("Actuarial Intern", "", {}, False, None),
        ("Graduate Management Trainee", "", {}, False, None),
        ("Industrial Attachment", "", {}, False, None),
        ("Senior Actuarial Analyst", "", {}, False, None),
        ("Assistant Risk Manager", "", {}, False, None),
        ("Actuarial Analyst", "Minimum two years required", {}, False, None),
        ("Risk Analyst", "Three years required", {}, False, None),
        ("Actuarial Analyst", "One to two years required", {}, True, CATEGORY_CORE),
        ("Accounts Assistant", "", {}, False, None),
        ("Tax Associate", "", {}, False, None),
        ("Audit Associate", "", {}, False, None),
        ("Finance Officer", "General accounting duties", {}, False, None),
        ("Remote Actuarial Analyst", "Worldwide", {"region": "global_remote", "location": "Worldwide"}, True, CATEGORY_CORE),
        ("Remote Risk Analyst", "Kenya eligible", {"region": "global_remote", "location": "Kenya"}, True, CATEGORY_ADJACENT),
        ("Remote Actuarial Analyst", "US residents only", {"region": "global_remote", "location": "US only"}, False, None),
        ("Remote Actuarial Analyst", "", {"region": "global_remote", "location": "Remote"}, True, CATEGORY_CORE),
        ("Actuarial Analyst", "", {}, True, CATEGORY_CORE),
    ]

    def test_matrix(self):
        for title, description, kwargs, expected, category in self.CASES:
            with self.subTest(title=title, description=description, kwargs=kwargs):
                result = assess(title, description, **kwargs)
                self.assertEqual(
                    result.include, expected,
                    msg=f"{title!r} -> {result.reasons}",
                )
                if expected:
                    self.assertEqual(result.category, category)

    def test_expired_vacancy_is_excluded(self):
        # Expiry is handled by is_expired, not assess; assert the helper.
        from filters import is_expired

        self.assertTrue(is_expired(date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 5)))
        self.assertFalse(is_expired(date(2026, 1, 10), date(2026, 1, 1), date(2026, 1, 5)))


class SeniorityTests(unittest.TestCase):
    def test_managerial_variants_rejected(self):
        for title in [
            "Assistant Risk Manager",
            "Deputy Compliance Manager",
            "Head of Actuarial",
            "Principal Actuarial Analyst",
            "Chief Risk Officer",
            "Director of Investments",
            "Team Lead - Underwriting",
        ]:
            with self.subTest(title=title):
                self.assertFalse(assess(title, "").include)

    def test_analyst_not_confused_with_manager(self):
        self.assertTrue(assess("Risk Management Analyst", "").include)


class TraineeTests(unittest.TestCase):
    def test_trainee_and_intern_rejected(self):
        for title in [
            "Actuarial Intern",
            "Actuarial Internship",
            "Graduate Trainee - Actuarial",
            "Management Trainee",
            "Industrial Attachment - Risk",
            "Actuarial Apprentice",
            "Graduate Programme - Insurance",
        ]:
            with self.subTest(title=title):
                self.assertFalse(assess(title, "").include)

    def test_graduate_analyst_allowed(self):
        self.assertTrue(assess("Graduate Actuarial Analyst", "").include)


class ExperienceExtractionTests(unittest.TestCase):
    def test_formats(self):
        cases = {
            "1 year": 1.0,
            "One year": 1.0,
            "1+ years": 1.0,
            "2+ years": 2.0,
            "Minimum of two years": 2.0,
            "At least 3 years": 3.0,
            "0-2 years": 0.0,
            "1-2 years": 1.0,
            "12 months": 1.0,
            "24 months": 2.0,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                info = extract_experience(text)
                self.assertAlmostEqual(info.min_years, expected, places=2)

    def test_preferred_is_not_mandatory(self):
        info = extract_experience("2+ years of experience preferred")
        self.assertAlmostEqual(info.min_years, 2.0)
        self.assertFalse(info.mandatory)

    def test_contract_duration_is_not_experience(self):
        info = extract_experience("This is a 2 year contract position")
        self.assertIsNone(info.min_years)

    def test_company_history_is_not_experience(self):
        info = extract_experience("Our company has over 20 years of experience in insurance")
        self.assertIsNone(info.min_years)

    def test_deadline_is_not_experience(self):
        info = extract_experience("Closing date: 26 August 2026")
        self.assertIsNone(info.min_years)

    def test_no_experience_required(self):
        info = extract_experience("No experience required; fresh graduates welcome")
        self.assertIsNone(info.min_years)
        self.assertFalse(info.unclear)


class GeographyTests(unittest.TestCase):
    def test_restricted_remote_rejected(self):
        for location, text in [
            ("US only", ""),
            ("Remote", "You must be authorised to work in the United States."),
            ("UK residents only", ""),
            ("Remote - Europe", ""),
            ("Remote", "Candidates must reside in Canada."),
        ]:
            with self.subTest(location=location, text=text):
                result = assess(
                    "Actuarial Analyst", text,
                    region="global_remote", location=location,
                )
                self.assertFalse(result.include)

    def test_eligible_remote_included(self):
        for location, text in [
            ("Worldwide", ""),
            ("Kenya", ""),
            ("Africa", ""),
            ("Remote", "We hire anywhere in the world."),
        ]:
            with self.subTest(location=location):
                result = assess(
                    "Actuarial Analyst", text,
                    region="global_remote", location=location,
                )
                self.assertTrue(result.include)
                self.assertFalse(any("unconfirmed" in r for r in result.review))

    def test_unclear_remote_requires_review(self):
        result = assess(
            "Actuarial Analyst", "",
            region="global_remote", location="Remote",
        )
        self.assertTrue(result.include)
        self.assertTrue(any("unconfirmed" in r for r in result.review))

    def test_kenyan_jobs_always_eligible(self):
        result = assess("Actuarial Analyst", "", region="kenya", location="Nairobi")
        self.assertTrue(result.include)


class QualificationTests(unittest.TestCase):
    def test_preferred_exams_do_not_flag_review(self):
        result = assess("Actuarial Officer", "Actuarial exams preferred.")
        self.assertTrue(result.include)
        self.assertFalse(any("exams required" in r for r in result.review))

    def test_required_exams_flag_review(self):
        result = assess("Actuarial Associate", "Professional actuarial exams required.")
        self.assertTrue(result.include)
        self.assertTrue(any("exams required" in r for r in result.review))

    def test_body_detection(self):
        info = extract_qualifications("Progress with IFoA exams is an added advantage")
        self.assertIn("IFOA", info.note)
        self.assertFalse(info.required)

    def test_actuarial_science_degree_signal(self):
        info = extract_qualifications("Bachelor's degree in Actuarial Science or related")
        self.assertTrue(info.mentions_actuarial_science)


class PrefilterTests(unittest.TestCase):
    def test_prefilter_is_cheap_and_correct(self):
        self.assertTrue(prefilter_title("Actuarial Analyst")[0])
        self.assertFalse(prefilter_title("Actuarial Intern")[0])
        self.assertFalse(prefilter_title("Accounts Assistant")[0])
        self.assertFalse(prefilter_title("Senior Risk Analyst")[0])

    def test_employer_suffix_is_not_used_as_field_evidence(self):
        # Company names like "Rock Investment Bank" must not make an HR role relevant.
        self.assertFalse(prefilter_title("Human Resource Officer at Rock Investment Bank")[0])
        self.assertFalse(prefilter_title("Operations Officer Job Kimisitu Investment Company")[0])
        self.assertTrue(prefilter_title("Actuarial Analyst at CIC Insurance")[0])

    def test_data_and_quant_roles_pass(self):
        for title in [
            "Data Analyst",
            "Quantitative Analyst",
            "Business Intelligence Analyst",
            "Research Analyst",
        ]:
            with self.subTest(title=title):
                self.assertTrue(prefilter_title(title)[0])


class DomainContextTests(unittest.TestCase):
    def test_generic_compliance_without_finance_context_excluded(self):
        description = (
            "Monitor garment factory compliance with buyer codes of conduct, "
            "conduct audits of working conditions and prepare corrective action "
            "plans for suppliers. " * 6
        )
        result = assess("Garment Compliance Officer", description)
        self.assertFalse(result.include)
        self.assertIn("no finance/insurance context", result.reasons)

    def test_compliance_in_bank_context_included(self):
        description = (
            "Support the bank's regulatory compliance programme, monitor AML "
            "controls and report to the governance committee. " * 6
        )
        result = assess("Compliance Officer", description)
        self.assertTrue(result.include)

    def test_data_analyst_without_context_excluded(self):
        description = (
            "Analyse student enrolment data, build dashboards and prepare "
            "reports for the academic registry. " * 8
        )
        self.assertFalse(assess("Data Analyst", description).include)

    def test_data_analyst_in_insurance_included(self):
        description = (
            "Analyse insurance claims and underwriting data, build predictive "
            "models and support pricing decisions. " * 6
        )
        result = assess("Data Analyst", description)
        self.assertTrue(result.include)
        self.assertEqual(result.category, CATEGORY_ADJACENT)


class DeadlineTests(unittest.TestCase):
    def test_parse_formats(self):
        today = date(2026, 8, 1)
        self.assertEqual(parse_deadline("Apply by 26th August 2026", today), date(2026, 8, 26))
        self.assertEqual(parse_deadline("Deadline: 26/08/2026", today), date(2026, 8, 26))
        self.assertEqual(parse_deadline("Closing today", today), today)

    def test_closing_soon_window(self):
        today = date(2026, 8, 1)
        self.assertTrue(is_closing_soon(date(2026, 8, 3), today))
        self.assertFalse(is_closing_soon(date(2026, 8, 10), today))
        self.assertFalse(is_closing_soon(date(2026, 7, 30), today))


if __name__ == "__main__":
    unittest.main()
