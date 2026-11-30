# Kenya Actuarial Job Alerts

A lightweight personal job-notification bot prioritising **pensions consulting**,
followed by other **actuarial and actuarial-adjacent**
early-career roles in Kenya, East Africa, and remote positions open to
Kenya-based candidates.

It runs on GitHub Actions three mornings a week, scans a set of job boards,
employer career pages and remote job APIs, applies deterministic relevance
rules, and emails an HTML digest. There is no server, database, frontend, user
account, or paid AI service.

Originally this repo tracked entry-level finance/accounting/audit/tax roles.
It now focuses on actuarial careers; the architecture, email delivery and
state mechanism are unchanged.

---

## What you get

An email on **Monday, Wednesday and Friday at 09:00 EAT** (06:00 UTC), but
only when there is something worth reading:

- **new** qualifying vacancies;
- vacancies **closing within the next 3 calendar days**;
- a **complete scanner outage** that needs attention (with a brief, friendly notice).

If nothing is new and no deadline is approaching, no email is sent. Empty
pension searches are normal. Individual source failures and technical exceptions
stay in workflow logs and do not clutter the digest or trigger empty emails.

Each digest is ordered **Pensions Consulting first**, then **Other Actuarial**,
then **Actuarial-Adjacent**, and grouped by source inside each section. Pensions
consulting candidates also receive description-enrichment priority. Every vacancy shows title,
employer, source, location, work mode, experience requirement, employment
type, deadline, exam requirements, a review warning where needed, and the
application link. Missing data is shown as "Not specified" — nothing is
invented.

---

## Career focus

### Included

**First priority: pensions consulting**

Pension and employee benefits valuations · defined benefit funding · retirement
scheme and benefit design · trustee advice · pension investment consulting ·
fund performance and asset allocation advice · pension risk modelling ·
asset-liability management · IAS 19 valuations.

**Second priority: other actuarial work**

Actuarial science · actuarial consulting · valuations · modelling · insurance
pricing · claims reserving · capital modelling · solvency · experience
investigations · insurance financial reporting · IFRS 17 · mortality and
morbidity.

**Third priority: actuarial-adjacent**

Risk management · compliance · insurance and reinsurance · underwriting ·
claims analysis · investments and asset management · portfolio and equity
research · quantitative analysis · data analytics · financial modelling.

### Excluded

Accounting · bookkeeping · accounts payable/receivable · taxation · audit ·
general finance operations · payroll · credit control and debt collection ·
sales and marketing · administrative and clerical work · unrelated software
development · internships, attachments, apprenticeships and trainee
programmes. Routine pension administration is also excluded: contribution
processing/reconciliation, member records/registrations, benefit payments and
member enquiries. Supplying data to external actuarial consultants is not
consulting by itself. Pension product sales remain excluded.

Mixed pension roles qualify for review only when their duties contain
substantive valuation or consulting work; the review warning asks you to
confirm that consulting is a substantial responsibility. An ambiguous
"Pensions Analyst" is retained for consulting-scope review, whereas a
"Pension Administrator" without consulting evidence is excluded. Pension
products in a company description do not automatically promote other jobs.
Existing historical vacancies are reassessed with these rules on every scan.

A vacancy is not included merely because CPA is listed as an accepted
qualification. Conversely, a genuinely actuarial/risk/investment role is not
excluded just because its description mentions accounting, tax or audit.

---

## Matching rules

All rules live in `filters.py` and are deterministic. Assessed exclusions are
logged with reasons; cheap title exclusions are available at debug log level.

### 1. Title and responsibilities

Relevant titles qualify without an entry-level keyword. Neutral titles such as
"Analyst" also proceed to description assessment and can qualify through
actuarial or relevant quantitative responsibilities. Accounting, audit and tax
roles do not qualify merely because an actuarial degree is accepted.

The employer suffix is stripped before title matching. Adjacent roles need
finance, insurance or quantitative context; isolated words in a company name
are insufficient. Generic pricing/reserves titles need actuarial or insurance
context. Ambiguous or incomplete information is surfaced for review.

### 2. Seniority — excluded outright

`senior`, `sr`, `manager`, `head`, `director`, `chief`, `principal`, `lead`,
`supervisor`, `vice president`, `general manager`, `executive`, `partner`,
`chairman`, `ceo`, `cfo`, `coo`, `cto`.

This is applied before relevance matching, so **"Assistant Risk Manager"** is
correctly treated as managerial.

### 3. Early-career programmes — excluded outright

`intern`, `internship`, `trainee`, `attachment`, `apprentice`,
`apprenticeship`, `graduate trainee`, `management trainee`,
`graduate programme/program/scheme`.

"Graduate Actuarial Analyst" is **not** a trainee programme and is kept.

### 4. Experience — target under two years

Extracted from the full description where available, otherwise the snippet.

| Requirement | Decision |
|---|---|
| No experience required | Include |
| Fresh graduates accepted | Include |
| Six months / one year / 1+ years | Include |
| One to two years / 0–2 years | Include |
| **Minimum two years** | **Exclude** |
| Two or more / two to three / three years | **Exclude** |
| Two-plus years but explicitly *preferred* | Include |
| Not specified | Include |
| Present but unclear | Include + review |

Supported formats include `1 year`, `One year`, `1+ years`, `2+ years`,
`Minimum of two years`, `At least 3 years`, `0–2 years`, `1-2 years`,
`12 months`, `24 months`, `four (4) years` (including apostrophised years). Contract durations ("2-year contract"), company
histories ("over 20 years"), graduation years and application deadlines are
ignored. The strongest mandatory lower bound is used when several requirements
are present. Preferred modifiers stay within the requirement clause; an unrelated
"Python preferred" must not weaken mandatory experience.

### 5. Geography

Kenyan on-site, hybrid and remote roles are included. A source being Kenyan
or East African never overrides explicit foreign residence/work requirements.
Foreign on-site/hybrid roles are excluded; regional roles must support remote
work from Kenya or be marked for eligibility review when genuinely unclear.

Remote/international roles are checked for eligibility from Kenya:

- **Include** when the vacancy location scope or explicit hiring language accepts
  worldwide, anywhere, Africa, Kenya, East Africa or EMEA candidates. A company
  describing itself as global is insufficient.
- **Exclude** when restricted to US/UK/EU/Canada/etc. residents, requires
  existing foreign work authorisation, or mandates relocation.
- **Include with review** when remote eligibility cannot be established.

### 6. Qualifications

Actuarial Science is the primary degree of interest; Mathematics, Statistics,
Financial Mathematics, Economics, Data Science and related quantitative
degrees are accepted signals. Mentions of IFoA / SOA / CAS exams never
auto-reject:

- exams **preferred/desirable** → included, no warning;
- exams **required** → included **for review**, so you can decide.

CFA, FRM and PRM requirements are also displayed; mandatory qualifications
produce an eligibility review warning rather than automatic rejection.

### 7. Employment type

Permanent, full-time, fixed-term and relevant contract roles are included.
Internships, attachments, apprenticeships and trainee programmes are excluded
regardless of duration.

---

## Email behaviour

Sent when any of these is true:

1. at least one **new** qualifying vacancy;
2. at least one vacancy **closing within 3 calendar days**;
3. a **complete source outage**, reported as a short human-readable notice.

A source returning no vacancies is normal, including pensions searches. Partial
source failures are logged for maintenance and do not appear in the email.

Suppressed when there are no new vacancies, no approaching deadlines and no
complete outages. There are no separate daily reminders or Sunday summaries.

The 3-day window also covers the Friday→Monday gap: a Tuesday deadline seen on
Friday is re-checked on Monday.

---

## Schedule

| Day | Kenya time | UTC |
|---|---|---|
| Monday | 09:00 | 06:00 |
| Wednesday | 09:00 | 06:00 |
| Friday | 09:00 | 06:00 |

Cron: `0 6 * * 1,3,5` in `.github/workflows/daily-scan.yml`. Manual
`workflow_dispatch` is retained. GitHub may delay scheduled runs by a few
minutes; 09:00 is the intended time, not a guarantee.

---

## Sources

### Automated sources — checked 29 November 2026

The [machine-readable verification report](docs/source-verification-2026-11-29.json)
records counts, sample URLs and description retrieval. That historical check
covered **23 sources**: **19 returned listings**, **4 returned recognised empty
states**, and **0 failed** in that run. ICPAK has since been removed because it is
accounting-focused; there are now **22 configured sources**. A retrieved vacancy is not necessarily
eligible. One description sample per populated source was checked; API sources
use their inline descriptions. This is a point-in-time check, not a guarantee.

| Source | Category | Region | Extraction method | Status | Known limitations |
|---|---|---|---|---|---|
| Actuarial Society of Kenya | Professional body | Kenya | Official HTML /careers/ links | Listing + sample description verified | Current sample is senior and excluded by filters |
| Octagon Africa | Pensions / actuarial consultancy | Kenya | Official HTML /join-our-team/ links | Listing + sample description verified | Current roles outside target scope; detail sample verified |
| Jubilee Insurance | Insurer | Kenya | Official HTML /ke/career/ links | Listing + sample description verified | Current samples are sales roles; PDF-only details require manual review |
| ACTSERV | Actuarial consultancy | Kenya | Official HTML + JobPosting parser | Empty listing verified; populated extraction unverified | Explicit empty state verified; populated vacancy format not live-verified |
| Zamara | Pensions / actuarial consultancy | Kenya | Official HTML + JobPosting parser | Empty listing verified; populated extraction unverified | Explicit empty state verified; populated vacancy format not live-verified |
| Retirement Benefits Authority | Pensions regulator | Kenya | Public embedded vacancy dataset | Empty listing verified; populated extraction unverified | Empty dataset verified; populated rows tested with synthetic fixture only |
| Capital Markets Authority | Market regulator | Kenya | Public vacancy HTML table | Empty listing verified; populated extraction unverified | Empty table verified; populated rows tested with synthetic fixture only |
| JobWebKenya | Job board | Kenya | WordPress RSS | Listing + sample description verified | Latest feed only; full details enriched |
| Corporate Staffing | Recruiter | Kenya | Insurance/banking RSS | Listing + sample description verified | Category feeds only; full details enriched |
| Career Point Kenya | Job board | Kenya | WordPress RSS | Listing + sample description verified | Latest feed only; old adverts may remain |
| Jobs in Kenya | Job board | Kenya | WPJobBoard RSS | Listing + sample description verified | Latest feed only |
| MyJobMag | Job board | Kenya | HTML searches + detail pages | Listing + sample description verified | First results page per query |
| BrighterMonday | Job board | Kenya | HTML searches + JobPosting details | Listing + sample description verified | First page per query; eligibility assessed per vacancy |
| BrighterMonday Uganda | Job board | East Africa | HTML searches + JobPosting details | Listing + sample description verified | Uganda-only roles excluded; remote scope must permit Kenya |
| CampusBiz | Job board | Kenya | HTML listings/details | Listing + sample description verified | Many internships; excluded by rules |
| Madison Insurance | Insurer | Kenya | Official HTML careers/details | Listing + sample description verified | Few openings; managerial roles excluded |
| NCBA Group | Bank | Kenya | Official HTML /blog/job/ links | Listing + sample description verified | Few openings; current legal role excluded |
| Remotive | Remote board | Global | Public JSON API | Listing + sample description verified | Restricted remote roles common; geography rules apply |
| Himalayas | Remote board | Global | Public JSON API | Listing + sample description verified | Latest 20 returned despite requested 100; limited coverage |
| RemoteOK | Remote board | Global | Public JSON API | Listing + sample description verified | Latest feed; many irrelevant roles |
| Jobicy | Remote board | Global | Public JSON API | Listing + sample description verified | Industry/tag queries; geography restrictions apply |
| Oliver Wyman | Actuarial/risk consultancy | Global | Lever public JSON API | Listing + sample description verified | Mostly foreign roles; 2 current listings on this board only |

ACTSERV and Zamara parsers use structured vacancies or public detail links and
recognise the observed explicit empty state. If a future layout cannot be
parsed, they warn rather than silently report no vacancies. RBA and CMA expose
public vacancy tables but had no current vacancies to test end-to-end; their
future populated formats and detail retrieval remain a documented limitation.

### Manual-only and unverified sources

Fuzu, Kenya Moja, SOA and The Actuary Jobs returned access challenges/403s on
29 November 2026; these protections were not bypassed. Summit's connection
failed. Actuarial Careers Inc. exposes descriptions but uses a basket/application
flow and mostly North American remote roles, so remains manual.

The other entries below were inherited from the earlier handover and were
**not independently reverified in this completion pass**. Their old failure
notes are diagnostic leads, not proof that automation is impossible. Some links
lead to homepages; follow the employer's current careers navigation manually.

| Source | Category | Region | Extraction method | Status | Known limitations |
|---|---|---|---|---|---|
| [Fuzu](https://www.fuzu.com/kenya/jobs) | Job board | Kenya | Manual link | Manual-only (checked this pass) | HTTP 403 challenge on 2026-11-29; disabled automated scanning, no bypass attempted |
| [IFoA / The Actuary Jobs](https://www.theactuaryjobs.com/jobs/) | Professional board | Global | Manual link | Manual-only (checked this pass) | HTTP 403 on 2026-11-29; manual only; many roles require UK eligibility |
| [SOA Job Center](https://jobs.soa.org/) | Professional board | Global | Manual link | Manual-only (checked this pass) | HTTP 403 challenge on 2026-11-29; not bypassed |
| [Actuarial Careers Inc.](https://www.actuarialcareers.com/remote/) | Specialist recruiter | Global | Manual link | Manual-only (checked this pass) | Public descriptions but basket-only application flow; mostly North America, remote eligibility requires review |
| [Kenya Moja](https://www.kenyamoja.com/jobs) | Job board | Kenya | Manual link | Manual-only (checked this pass) | HTTP 403 on 2026-11-29; not bypassed |
| [Summit Recruitment](https://www.summitrecruitment-search.com/jobs/) | Recruiter | Kenya | Manual link | Manual-only (checked this pass) | Connection failed on 2026-11-29; no reliable extraction verified |
| [Britam](https://britam.com/careers/) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Static careers page; vacancies not machine-readable |
| [Old Mutual Kenya](https://www.oldmutual.co.ke/careers/) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Careers page returns 404; roles usually posted on BrighterMonday |
| [CIC Insurance Group](https://www.cic.co.ke/careers/) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Connection timeouts from CI |
| [ICEA LION](https://www.icealion.com/) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Careers path returns 404 |
| [APA Insurance](https://www.apainsurance.org/) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Careers page gateway timeout |
| [AAR Insurance](https://www.aar.co.ke/) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: TLS certificate verification failure |
| [GA Insurance](https://www.gainsurance.co.ke/) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: DNS failure |
| [Liberty Kenya](https://www.liberty.co.ke/) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Cloudflare 403 |
| [SanlamAllianz Kenya](https://ke.sanlamallianz.com/life-insurance/about/careers) | Insurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Static careers page |
| [Kenya Reinsurance](https://www.kenyare.co.ke/) | Reinsurer | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Careers path returns 404 |
| [Africa Re](https://www.africa-re.com/) | Reinsurer | Africa | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Careers path returns 404 |
| [ZEP-RE](https://zep-re.com/about-us/careers/) | Reinsurer | Africa | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Static careers page |
| [Equity Group](https://equitygroupholdings.com/ke/careers) | Bank | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: JavaScript-only shell |
| [KCB Group](https://kcbgroup.com/careers/) | Bank | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Cloudflare 403 |
| [Absa Kenya](https://www.absa.africa/absaafrica/careers/) | Bank | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Redirects to group site |
| [Standard Chartered Kenya](https://www.sc.com/ke/careers/) | Bank | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Redirects to global careers |
| [Co-operative Bank](https://www.co-opbank.co.ke/careers/) | Bank | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Static careers page |
| [I&M Group](https://www.imbankgroup.com/careers/) | Bank | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Cloudflare 403 |
| [Stanbic Kenya](https://www.standardbank.co.ke/) | Bank | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: DNS failure |
| [Insurance Regulatory Authority](https://www.ira.go.ke/index.php/careers) | Regulator | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Careers page has no machine-readable listings |
| [Central Bank of Kenya](https://www.centralbank.go.ke/careers/) | Regulator | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Cloudflare 403 |
| [NSSF Kenya](https://www.nssf.or.ke/careers) | Public sector | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Static page; no anchors |
| [Public Service Commission](https://psckjobs.go.ke/) | Public sector | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: JavaScript application; no public API |
| [KNBS](https://www.knbs.or.ke/) | Public sector | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: TLS certificate verification failure |
| [LinkedIn](https://www.linkedin.com/jobs/search/?keywords=actuarial+OR+pensions+OR+%22risk+analyst%22+OR+%22investment+analyst%22&location=Kenya&f_TPR=r604800) | Manual search | Global | Manual link | Manual by design | Not scraped (ToS); pre-filled search link |
| [Careerjet Kenya](https://www.careerjet.co.ke/) | Aggregator | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Returns a consent shell to bots |
| [Jooble Kenya](https://ke.jooble.org/) | Aggregator | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: DNS failure |
| [UN Jobs Kenya](https://unjobs.org/duty_stations/kenya) | Aggregator | Kenya | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Cloudflare 403 |
| [Impactpool](https://www.impactpool.org/countries/kenya) | Aggregator | Global | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: Cloudflare 403 |
| [ReliefWeb](https://reliefweb.int/jobs?search%5Bcountry%5D=Kenya) | Aggregator | Global | Manual link | Manual-only / automation unverified | Earlier handover, not reverified: API requires an approved appname |

`python3 scanner.py --list-sources` prints both registries.

### Adding a source

1. Verify the page exists and how vacancies are published.
2. Prefer an official RSS/JSON API or ATS (Greenhouse, Lever, Workable,
   SmartRecruiters, Ashby).
3. Implement a fetcher in `sources.py` that returns `(jobs, error_or_None)`.
4. Register it in `SOURCE_SPECS` with `region` and `priority`
   (lower number = preferred when deduplicating).
5. Test it: `python3 scripts/live_check.py --only "Your Source" --enrich 2`.
6. If it cannot be automated, add it to `MANUAL_SOURCES` instead.

Example:

```python
def fetch_example() -> tuple[list[Job], Optional[str]]:
    try:
        jobs = _jobs_from_rss("https://example.co.ke/feed/", "Example Board")
        return jobs, None
    except Exception as exc:
        return [], f"Example Board scan failed — {exc}"
```

For ATS boards, add a verified token to `ATS_BOARDS`:

```python
ATS_BOARDS = [
    ("lever", "oliverwyman", "Oliver Wyman"),
    ("greenhouse", "some-token", "Company Name"),
]
```

---

## Local development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### Safe dry run

```bash
python3 scanner.py --dry-run
```

- fetches and filters;
- writes `digest-preview.html` for visual checking;
- **does not send email**;
- **does not modify `state.json`**.

Useful variants:

```bash
python3 scanner.py --dry-run --no-enrich          # faster, skips description fetches
python3 scanner.py --dry-run --enrich-limit 40    # cap description fetches
python3 scanner.py --dry-run --write-state        # opt in to state updates
python3 scanner.py --list-sources
```

### Tests

```bash
python3 -m unittest discover -s tests -t . -v
```

The suite covers the required inclusion/exclusion matrix, experience and
geography extraction, qualification handling, deduplication, state
compatibility, email suppression/retries, malformed fields, source isolation,
HTML escaping, official listing fixtures, and the cron schedule. See the
[completion report](docs/implementation-report.md) for recorded results.

### Live source check

```bash
python3 scripts/live_check.py
python3 scripts/live_check.py --enrich 1 --workers 4 --report /tmp/source-check.json
python3 scripts/live_check.py --only MyJobMag BrighterMonday
```

This hits the real websites, never sends email and never touches state.
It exits nonzero for request or sampled description failures; `empty` means a
recognised empty listing, not a failed request. `--workers` is capped at four.
Do not retry blocked sources aggressively or bypass access controls.

---

## Production setup

### 1. Secrets

**Settings → Secrets and variables → Actions:**

| Secret | Value |
|---|---|
| `EMAIL_USER` | Gmail address |
| `EMAIL_PASS` | 16-character Gmail App Password |
| `EMAIL_TO` | Recipient address |

Secrets are read only from the environment. They are never logged or
committed.

### 2. Test the workflow

Actions → **Kenya Actuarial Job Scan (Mon/Wed/Fri)** → **Run workflow**.
To explicitly request an email of the current results even when nothing is
new or closing soon, enable **send_email_now**. This defaults to false.
The CLI equivalent is `python3 scanner.py --send-now`; adding `--dry-run`
still prevents email and production-state writes.

The workflow runs the unit tests first, then the scanner, then commits
`state.json` if it changed.

---

## State, freshness and duplicates

`state.json` remains a JSON object keyed by vacancy URL. New records also
retain public descriptions, location, region, reference, URL aliases and
`notified_at`, so later scans can reapply the eligibility rules. Existing records
remain readable; missing fields are treated as unknown and shown for review.

- Only vacancies with a verifiable posting date from the last **14 calendar
  days** are emailed (exactly 14 days is included). Older postings are excluded
  even with a future deadline. Unknown dates are excluded, not replaced with
  the discovery date. The earliest known posting date is preserved across
  duplicate listings and history. Past deadlines are also excluded.
- Records last seen more than 30 days ago are pruned;
  malformed historical records are preserved for repair.
- Eligible historical listings are carried into a digest even if absent from
  the latest source results, with **Availability unconfirmed** warnings. Their
  `last_seen` is not advanced and they can still produce deadline reminders.
- Previously stored finance/accounting roles are reassessed and excluded.
- Cross-source identity uses normalised title/employer plus corroborating
  location, deadline or reference. Conflicting details stay separate; uncertain
  matches stay separate. Official employer/ATS sources have priority, with the
  other URLs retained as aliases.
- Notification status follows corroborated identities across sources. State is
  written atomically after successful delivery (or when no email is needed).
  SMTP failure leaves state unchanged for retry. A crash after SMTP accepts a
  message but before saving state can still cause a duplicate notification.
- Corrupt JSON stops the run rather than overwriting history. Restore a valid
  copy from Git history, then retry. Source failures never reset state.

---

## Tuning

Everything is in `filters.py`, grouped into clearly labelled sections:

| Constant | Purpose |
|---|---|
| `PENSION_DOMAIN_KEYWORDS` | Pensions/retirement scope |
| `PENSION_CONSULTING_TITLE_KEYWORDS` / `PENSION_CONSULTING_DUTIES` | Consulting and valuation evidence |
| `PENSION_ADMIN_TITLE_KEYWORDS` / `PENSION_ADMIN_DUTIES` | Routine administration exclusion |
| `CORE_FIELD_KEYWORDS` | Other actuarial fields |
| `ADJACENT_FIELD_KEYWORDS` | Adjacent fields |
| `ROLE_KEYWORDS` | Accepted role words |
| `SENIORITY_KEYWORDS` | Rejected seniority |
| `EARLY_CAREER_KEYWORDS` | Rejected programmes |
| `HARD_EXCLUDE_FUNCTIONS` | Out-of-scope functions |
| `MIXED_FUNCTION_KEYWORDS` | Ambiguous titles → review |
| `DOMAIN_ANCHOR_KEYWORDS` | Finance/insurance context for adjacent roles |
| `MAX_MANDATORY_EXPERIENCE_YEARS` | Experience ceiling (default 2) |
| `FRESHNESS_DAYS` | Undated listing lifetime (14) |
| `STATE_RETENTION_DAYS` | State retention (30) |
| `CLOSING_SOON_DAYS` | Deadline window (3) |

---

## Known limitations

- Experience extraction is heuristic. Unusual phrasing may be missed; the
  vacancy is then included and flagged **review** rather than silently
  dropped.
- Remote geographic eligibility is heuristic. Unclear cases are included with
  **"remote eligibility unconfirmed"**.
- Only the first page of results is read on search-based boards.
- Description enrichment is capped (default 120 fetches / 300 seconds per run)
  so one slow site cannot stall the job. Candidates beyond the cap are kept as
  **review** rather than silently dropped.
- Deduplication is conservative: incomplete or differently formatted identity
  fields can leave duplicates. This is preferred to merging distinct vacancies.
- Several major Kenyan employers block automated access; they remain manual.
- Workday was evaluated, but no verified relevant board could be configured.
  The generic ATS layer covers Greenhouse, Lever, Workable, SmartRecruiters
  and Ashby.
- Fuzu returned HTTP 403 during verification and is manual-only. No claim is
  made that it works from GitHub Actions.
- Posting-date extraction covers ISO/RFC dates, Unix seconds/milliseconds,
  public structured job data, HTML time tags and common relative age labels.
  Date coverage varies by source; undated vacancies are omitted under the
  strict freshness rule, even if they otherwise look relevant.
- Deadline parsing covers common formats only; absence of a deadline does not
  mean the vacancy is open indefinitely.
- A source listing is not proof an application is still accepted. Historical
  vacancies absent from the current results are explicitly marked unconfirmed.
- Four specialist/public-sector pages had no current vacancies. Populated
  extraction and detail retrieval need another live check when roles appear.
- PDF-only details are not parsed. These vacancies remain marked for manual
  review; missing requirements are never invented.

---

## Security

- Email credentials and tokens live only in GitHub Actions secrets.
- Nothing sensitive is printed or committed.
- `state.json` contains public vacancy metadata and descriptions; no credentials.
- Do not add credentials to source files or the README.
- Test emails require explicit approval; dry runs never send.

---

## Project layout

```
kenya-job-agent/
├── .github/workflows/daily-scan.yml   # Mon/Wed/Fri schedule + tests
├── scanner.py                         # orchestration, state, email decision
├── sources.py                         # all source integrations + manual registry
├── filters.py                         # relevance rules engine
├── emailer.py                         # HTML digest + Gmail SMTP
├── state.json                         # dedup / freshness store
├── scripts/live_check.py              # live source diagnostics + JSON report
├── docs/source-verification-2026-11-29.json # checked source evidence
├── tests/                             # unittest suite
├── requirements.txt
└── README.md
```
