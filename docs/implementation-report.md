# Actuarial bot completion review

Completed locally on 29 November 2026. No push, deployment, workflow dispatch or
real email was performed. Production `state.json` was preserved.

## Changes

- `filters.py`: relevant professional titles no longer need entry-level words;
  neutral titles can qualify through responsibilities. Unrelated pricing,
  clerical and language-training roles are excluded. Mandatory experience uses
  the strongest lower bound, protects ranges and separates preferred clauses.
  Source region cannot override foreign residence requirements. Required
  actuarial/risk/investment qualifications produce review warnings.
- `scanner.py`: full-description enrichment also runs for RSS summaries;
  structured detail metadata fills deadlines, locations and employer names.
  Missing descriptions are visible. History is reassessed and carried for
  reminders with unconfirmed availability. Duplicates need corroborating
  identity, preserve conflicting vacancies and retain URL aliases. State is
  written atomically after successful notification; delivery failure preserves
  history for retry. Corrupt state stops safely and produces a failure alert
  in production mode. Dry runs never send email.
- `sources.py`: added TASK, Octagon, Jubilee and empty-listing monitors for
  ACTSERV, Zamara, RBA and CMA. Public JobPosting data is parsed. Partial source
  failures and unexpected structures are reported. Blocked requests are not
  retried; requests have timeouts, a small transient retry budget and a per-host
  request interval. Fuzu is manual-only after its access challenge.
- `emailer.py`: retains the digest layout and Core Actuarial-first source
  groups, with metadata, review warnings and approaching deadlines. Historical
  entries absent from the scan say availability is unconfirmed. Missing
  employers use “Not specified.”
- `.github/workflows/daily-scan.yml`: Monday/Wednesday/Friday at 06:00 UTC
  (09:00 Kenya), manual dispatch retained, tests run before scanning. This
  configuration is local until approved for pushing.
- `README.md`: revised behavior, source coverage/status tables, safe testing,
  state compatibility, extension instructions and limitations.

## New files

- `scripts/live_check.py`: read-only source checks, sampled descriptions and
  optional JSON report. No email or state mutation.
- `tests/test_filters.py`, `tests/test_scanner.py`, `tests/test_email.py`,
  `tests/test_sources.py`, `tests/test_regressions.py`, `tests/__init__.py`.
- Seven small public HTML listing fragments in `tests/fixtures/`, captured
  from the official TASK, Octagon, Jubilee, ACTSERV, Zamara, RBA and CMA pages.
  RBA/CMA populated-row examples are synthetic and labelled accordingly.
- `docs/source-verification-2026-11-29.json`: actual source check evidence.
- This report.

## Verification

- `python3 -m unittest discover -s tests -t .`: **133 tests passed**.
- All **23 configured sources** were tested live: **19 returned listings**,
  **4 returned recognised empty states**, and **0 failed**. Each populated
  source had one description sample retrieved or its inline API description
  checked. Counts and sample URLs are in the JSON report.
- Initial end-to-end `python3 scanner.py --dry-run --enrich-limit 40`:
  805 raw listings; 40 descriptions fetched successfully; no source warnings.
  Its output exposed incidental-keyword matches that were subsequently tightened
  and covered with regression tests. It did not send email or modify state.
- Full end-to-end `python3 scanner.py --dry-run` with the normal description
  budget: **805 raw listings**, **104 descriptions retrieved**, **0 source
  warnings**, **0 description fetch failures**, exit code **0**. Production state
  remained byte-for-byte unchanged (131 historical entries). Review of those
  results prompted final targeted fixes for sales relationship roles, the
  “four (4) years” experience format and insurance technology eligibility
  warnings; all are covered by the final regression suite. The generated local
  preview precedes those last targeted fixes; rerun dry-run to refresh it.

## Remaining operational limits

- ACTSERV, Zamara, RBA and CMA were empty. Their populated vacancy layouts and
  individual details cannot yet be fully live-verified. Parsers have fixtures
  and warn when an unexpected populated layout appears.
- Fuzu, Kenya Moja, SOA and The Actuary Jobs returned access challenges/403s;
  no bypass was attempted. Summit's connection failed. Actuarial Careers Inc.
  remains manual because of its application flow and unclear Kenya eligibility.
  Other manual employer links retain explicitly unverified handover notes.
- Workday has no configured verified board. Greenhouse/Workable/SmartRecruiters/
  Ashby helpers exist, but only the configured Lever board was tested live.
- First-page/latest-feed limits, description request/time budgets and heuristic
  experience/geography/relevance parsing can leave missed jobs or review items.
- PDF-only descriptions are not extracted. Application availability is not
  guaranteed by a listing; carried records are explicitly marked unconfirmed.
- Conservative deduplication can leave duplicates when employer/location/date
  information differs or is absent. Reused URLs and a crash between SMTP
  acceptance and saving state can still cause notification edge cases.

No new dependency, service, secret, recipient or account configuration is
required. Existing email environment variables remain unchanged.

## Pensions consulting priority update

The user's subsequent preference supersedes the original broad pensions scope:
Pensions Consulting appears first, Other Actuarial second, Actuarial-Adjacent
third. Pension consulting candidates get the description budget first, and
consulting employers/search queries are visited before general insurance and
adjacent queries where practical. The same experience, geography, seniority,
schedule and email rules continue to apply.

Routine pension administration, data supply to external actuaries and pension
product sales are excluded. Mixed roles need substantive consulting evidence
and carry a review warning. Ambiguous pensions analyst titles remain reviewable.
Historical records are reassessed; no production state migration is required.
The new category is stored as `pensions_consulting`, alongside existing `core`
and `adjacent` values. `tests/test_pensions.py` covers the new boundaries,
ordering, search focus, enrichment priority and old-state handling.

Validation for this update: **152 automated tests passed**, including 19 new
pensions-focused tests. The mocked dry-run confirms enrichment priority without
sending email or writing state. Production state remains unchanged. Live source
extraction was not rerun for this filtering/presentation update; the earlier
source-verification report remains a dated snapshot.

## Digest cleanup and publication freshness update

ICPAK was removed from scanning and from historical digest candidates because
its accounting-heavy proxy does not fit this search. There are now 22 active
sources; the 23-source verification JSON is a historical snapshot. Empty
searches are normal, partial failures remain in logs, and the email no longer
contains technical exceptions. A complete outage gets a brief friendly notice.

Only jobs posted within the last 14 days are included, even if their deadlines
are later. Posting dates must be verifiable; first-seen dates never substitute
for posting dates. The earliest known posting date is retained across duplicate
boards and historical records. The email displays the posting date. Undated
listings are excluded to enforce this preference.

Validation: 170 automated tests passed, including 18 new posting-date, empty
search, retired-source and quiet-digest checks. No email was resent.
