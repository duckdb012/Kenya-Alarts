"""Source registry and parser tests (offline, no network)."""

from __future__ import annotations

import unittest

import sources
from sources import (
    MANUAL_SOURCES,
    SOURCE_SPECS,
    _clean_url,
    _guess_location,
    _text_from_html,
)


class RegistryTests(unittest.TestCase):
    def test_registry_is_not_empty(self):
        self.assertGreater(len(SOURCE_SPECS), 10)

    def test_names_are_unique(self):
        names = [spec.name for spec in SOURCE_SPECS]
        self.assertEqual(len(names), len(set(names)))

    def test_all_fetchers_callable(self):
        for spec in SOURCE_SPECS:
            with self.subTest(source=spec.name):
                self.assertTrue(callable(spec.fetcher))

    def test_every_source_has_region(self):
        for spec in SOURCE_SPECS:
            with self.subTest(source=spec.name):
                self.assertIn(spec.region, {"kenya", "east_africa", "global_remote"})

    def test_manual_sources_are_documented(self):
        self.assertGreater(len(MANUAL_SOURCES), 20)
        for item in MANUAL_SOURCES:
            with self.subTest(source=item["name"]):
                for key in ("name", "category", "region", "url", "note"):
                    self.assertIn(key, item)

    def test_manual_sources_are_not_in_automated_registry(self):
        automated = {spec.name for spec in SOURCE_SPECS}
        manual = {item["name"] for item in MANUAL_SOURCES}
        # A source must never be claimed as both.
        self.assertEqual(automated & manual, set())


class ParserTests(unittest.TestCase):
    def test_clean_url_strips_utm_and_fragment(self):
        url = "https://example.com/job/123/?utm_source=x&ref=y#apply"
        cleaned = _clean_url(url)
        self.assertNotIn("utm_source", cleaned)
        self.assertNotIn("#", cleaned)
        self.assertIn("ref=y", cleaned)

    def test_text_from_html_strips_scripts(self):
        html = "<html><script>bad()</script><body><h1>Actuarial Analyst</h1><p>Nairobi</p></body></html>"
        text = _text_from_html(html)
        self.assertIn("Actuarial Analyst", text)
        self.assertNotIn("bad()", text)

    def test_guess_location(self):
        self.assertEqual(_guess_location("Based in Nairobi, Kenya"), "Nairobi")
        self.assertEqual(_guess_location("Fully remote role"), "Remote")
        self.assertEqual(_guess_location("No location here"), "")

    def test_generic_read_more_anchor_uses_card_heading(self):
        from bs4 import BeautifulSoup

        from sources import _anchor_title

        html = (
            "<div class='card'><h3>Assistant Portfolio Manager</h3>"
            "<p>Location: Nairobi, Kenya</p>"
            "<a href='https://example.com/careers/assistant-portfolio-manager/'>READ MORE</a></div>"
        )
        anchor = BeautifulSoup(html, "html.parser").find("a")
        self.assertEqual(
            _anchor_title(anchor, "https://example.com/careers/assistant-portfolio-manager/"),
            "Assistant Portfolio Manager",
        )

    def test_generic_anchor_falls_back_to_slug(self):
        from bs4 import BeautifulSoup

        from sources import _anchor_title

        anchor = BeautifulSoup("<a href='/x/risk-analyst/'>READ MORE</a>", "html.parser").find("a")
        self.assertEqual(_anchor_title(anchor, "https://example.com/x/risk-analyst/"), "Risk Analyst")


class AtsConfigTests(unittest.TestCase):
    def test_enabled_boards_have_valid_kinds(self):
        for kind, token, name in sources.ATS_BOARDS:
            with self.subTest(name=name):
                self.assertIn(kind, {"greenhouse", "lever", "workable", "smartrecruiters", "ashby"})
                self.assertTrue(token)
                self.assertTrue(name)


if __name__ == "__main__":
    unittest.main()
