"""Job source integrations.

Every fetcher returns ``(jobs, error_message)``. A failure in one source must
never raise out of its wrapper — the scanner isolates each source.

Sources fall into four groups:

* Kenyan job boards        — RSS or HTML scraping
* Regional boards          — BrighterMonday Uganda (East Africa)
* Employer/professional pages — Madison, NCBA, TASK, Octagon, Jubilee
* Specialist/public monitors — ACTSERV, Zamara, RBA and CMA (empty when checked)
* Remote/ATS feeds         — Remotive, Himalayas, RemoteOK, Jobicy, Lever

Sources that could not be automated reliably are listed in ``MANUAL_SOURCES``
and documented in the README as manual-only. They are never presented as
working integrations.
"""

from __future__ import annotations

import logging
import json
import re
import time
import threading
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Optional
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

import feedparser
import requests
from bs4 import BeautifulSoup

from filters import company_from_title, parse_deadline

log = logging.getLogger("scanner.sources")

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36 (+kenya-actuarial-job-agent)"
)
TIMEOUT = 25
RETRIES = 2
MAX_DESCRIPTION_CHARS = 12000
REQUEST_INTERVAL_SECONDS = 0.25
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST: dict[str, float] = {}

# Pre-filled LinkedIn search for manual checking (never scraped).
LINKEDIN_MANUAL_URL = (
    "https://www.linkedin.com/jobs/search/?"
    + urlencode(
        {
            "keywords": "\"pensions consultant\" OR \"pension valuation\" OR actuarial OR \"risk analyst\" OR \"investment analyst\"",
            "location": "Kenya",
            "f_TPR": "r604800",
        }
    )
)

KENYA_CITIES = [
    "nairobi", "mombasa", "kisumu", "nakuru", "eldoret", "thika", "nyeri",
    "meru", "kakamega", "kitale", "malindi", "kericho", "embu", "machakos",
    "naivasha", "garissa", "kisii", "busia", "bomet", "bungoma", "kajiado",
]


@dataclass
class Job:
    title: str
    url: str
    source: str
    company: Optional[str] = None
    snippet: str = ""
    description: str = ""
    location: str = ""
    deadline_raw: Optional[str] = None
    deadline: Optional[date] = None
    published: Optional[str] = None
    region: str = "kenya"
    priority: int = 50
    needs_enrich: bool = True

    # Filled in by the scanner after assessment.
    category: Optional[str] = None
    review: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    experience: str = ""
    employment_type: str = ""
    work_mode: str = ""
    exams: str = ""
    role_hits: list[str] = field(default_factory=list)
    field_hits: list[str] = field(default_factory=list)
    is_new: bool = False
    dedup_key: str = ""
    also_on: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    reference: str = ""
    description_error: str = ""
    carried: bool = False

    def __post_init__(self):
        # Treat malformed external fields as missing rather than letting one
        # bad API record abort all candidates.
        for name in ("title", "url", "source", "snippet", "description", "location", "reference"):
            if not isinstance(getattr(self, name), str):
                setattr(self, name, "")
        for name in ("company", "deadline_raw", "published"):
            if getattr(self, name) is not None and not isinstance(getattr(self, name), str):
                setattr(self, name, None)
        if not isinstance(self.priority, int):
            self.priority = 50
        if self.region not in {"kenya", "east_africa", "global_remote"}:
            self.region = "global_remote"
        if not isinstance(self.aliases, list):
            self.aliases = []
        self.aliases = [u for u in self.aliases if isinstance(u, str) and u.startswith(("https://", "http://"))]

    def text(self) -> str:
        return self.description or self.snippet or ""


@dataclass(frozen=True)
class SourceSpec:
    name: str
    fetcher: Callable[[], tuple[list[Job], Optional[str]]]
    region: str = "kenya"
    priority: int = 50
    needs_enrich: bool = True


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-KE,en;q=0.9",
        }
    )
    return s


def _get(url: str) -> requests.Response:
    """GET with a small retry budget for transient failures."""
    last: Optional[Exception] = None
    for attempt in range(RETRIES):
        try:
            host = urlparse(url).netloc
            with _REQUEST_LOCK:
                delay = REQUEST_INTERVAL_SECONDS - (time.monotonic() - _LAST_REQUEST.get(host, 0))
                if delay > 0:
                    time.sleep(delay)
                _LAST_REQUEST[host] = time.monotonic()
            r = _session().get(url, timeout=TIMEOUT)
            if r.status_code >= 500:
                raise requests.HTTPError(f"{r.status_code} server error", response=r)
            if r.status_code in (401, 403, 429):
                raise PermissionError(f"blocked/rate-limited (HTTP {r.status_code})")
            r.raise_for_status()
            return r
        except PermissionError:
            raise
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code < 500:
                raise
            last = exc
        except Exception as exc:  # noqa: BLE001 - retried below
            last = exc
            if attempt + 1 < RETRIES:
                time.sleep(1.0 + attempt)
    raise last  # type: ignore[misc]


def _get_json(url: str):
    r = _get(url)
    return r.json()


def _clean_url(url: str) -> str:
    """Strip tracking params so the same job doesn't duplicate across variants."""
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    keep = {k: v for k, v in qs.items() if not k.lower().startswith("utm_")}
    query = urlencode({k: v[0] for k, v in keep.items()}) if keep else ""
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", query, ""))


def _strip_html(html: str) -> str:
    return BeautifulSoup(html if isinstance(html, str) else "", "html.parser").get_text(" ", strip=True)


def _text_from_html(html: str, max_chars: int = MAX_DESCRIPTION_CHARS) -> str:
    soup = BeautifulSoup(html if isinstance(html, str) else "", "html.parser")
    for block in soup.find_all(["p", "li", "h1", "h2", "h3", "h4", "br"]):
        block.insert_before("\n")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
        tag.decompose()
    text = "\n".join(" ".join(line.split()) for line in soup.get_text(" ", strip=True).splitlines() if line.strip())
    return text[:max_chars]


def _guess_location(text: str) -> str:
    low = (text or "").lower()
    for city in KENYA_CITIES:
        if re.search(rf"\b{city}\b", low):
            return city.title()
    for city, country in [("kampala", "Uganda"), ("kigali", "Rwanda"), ("dar es salaam", "Tanzania"),
                          ("london", "United Kingdom"), ("johannesburg", "South Africa")]:
        if re.search(rf"\b{city}\b", low):
            return f"{city.title()}, {country}"
    if re.search(r"\bremote\b", low):
        return "Remote"
    return ""


def _guess_company_from_context(title: str, context: str) -> Optional[str]:
    company = company_from_title(title)
    if company:
        return company
    # Many cards render "Company" as the line after the title.
    rest = context
    if rest.lower().startswith(title.lower()):
        rest = rest[len(title):].strip(" -|\u2022")
    chunk = re.split(
        r"\b(?:Nairobi|Mombasa|Kisumu|Nakuru|Eldoret|Kenya|Remote|Hybrid|"
        r"Full Time|Part Time|Contract|Permanent|Confidential|KSh|KES)\b",
        rest,
        maxsplit=1,
    )[0].strip(" -|\u2022")
    if 2 < len(chunk) < 90:
        return chunk
    return None


_MONTH_YEAR_TAIL = re.compile(
    r"\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?\s*\d{4}\s*$",
    re.I,
)


def _is_noisy_company(company: Optional[str], title: str) -> bool:
    if not company:
        return True
    low = company.lower().strip()
    if len(low) < 3 or len(low) > 90:
        return True
    if low in title.lower():
        return True
    if re.match(r"^[a-z]\s", low):
        return True
    if any(ch in company for ch in "|·"):
        return True
    return False


def refine_company(job: Job) -> None:
    """Prefer the employer stated in the detail page title over card noise.

    BrighterMonday cards often yield values like "C ACTUARIAL ASSISTANT CIC
    Group"; the detail page title is "ACTUARIAL ASSISTANT at CIC Insurance".
    """
    if not job.description:
        return
    head = job.description[:260]
    match = re.match(r"\s*(.{3,120}?)\s+at\s+(.{2,100}?)\s*(?:\||·|–|—|$)", head, re.I)
    if not match:
        return
    candidate = _MONTH_YEAR_TAIL.sub("", match.group(2)).strip(" -|·")
    if candidate and not _is_noisy_company(candidate, job.title):
        if _is_noisy_company(job.company, job.title):
            job.company = candidate


# ---------------------------------------------------------------------------
# Generic fetchers
# ---------------------------------------------------------------------------
def _jobs_from_rss(
    feed_url: str,
    source: str,
    *,
    region: str = "kenya",
    priority: int = 50,
) -> list[Job]:
    resp = _get(feed_url)
    feed = feedparser.parse(resp.content)
    if getattr(feed, "bozo", False) and not feed.entries:
        raise RuntimeError(
            f"RSS parse failed for {feed_url}: {getattr(feed, 'bozo_exception', '')}"
        )

    if not getattr(feed, "version", "") and not feed.entries:
        raise RuntimeError("Response is not a recognised RSS/Atom feed")
    jobs: list[Job] = []
    for entry in feed.entries:
        title = _strip_html(getattr(entry, "title", "") or "")
        link = getattr(entry, "link", "") or ""
        if not title or not link:
            continue
        summary = getattr(entry, "summary", "") or ""
        content = ""
        if getattr(entry, "content", None):
            content = entry.content[0].value
        description = _text_from_html(content or summary)[:MAX_DESCRIPTION_CHARS]
        deadline = parse_deadline(description)
        published = getattr(entry, "published", None) or getattr(entry, "updated", None)
        jobs.append(
            Job(
                title=title,
                url=_clean_url(link),
                source=source,
                company=company_from_title(title),
                snippet=description[:500],
                description=description,
                location=_guess_location(description),
                deadline_raw=deadline.isoformat() if deadline else None,
                published=published,
                region=region,
                priority=priority,
                needs_enrich=True,
            )
        )
    return jobs


def _anchor_title(a, abs_url: str) -> str:
    """Resolve a usable title for an anchor, even when the text is 'READ MORE'."""
    generic = {
        "read more", "read  more", "apply", "apply now", "view job",
        "find out more", "details", "more", "learn more", "see more",
    }
    heading = a.find(["h1", "h2", "h3", "h4", "h5", "h6"])
    if heading:
        return heading.get_text(" ", strip=True)
    text = a.get_text(" ", strip=True)
    if text and text.lower() not in generic and len(text) >= 5:
        return text

    # Climb a few levels looking for a heading inside the same card.
    node = a
    for _ in range(4):
        parent = node.parent
        if parent is None:
            break
        for tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            heading = parent.find(tag)
            if heading:
                heading_text = heading.get_text(" ", strip=True)
                if heading_text and len(heading_text) >= 5:
                    return heading_text
        node = parent

    # Last resort: humanise the URL slug.
    slug = urlparse(abs_url).path.rstrip("/").split("/")[-1]
    slug = re.sub(r"[-_]+", " ", slug).strip()
    return slug.title() if len(slug) >= 5 else ""


def _anchor_jobs(
    html: str,
    base_url: str,
    source: str,
    href_predicate: Callable[[str], bool],
    *,
    region: str = "kenya",
    priority: int = 50,
) -> list[Job]:
    """Resilient scraper: find anchors matching a URL predicate, read nearby text.

    Keys off href paths rather than CSS classes, which change constantly.
    """
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    jobs: list[Job] = []

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        abs_url = urljoin(base_url, href)
        if not href_predicate(abs_url):
            continue
        title = _anchor_title(a, abs_url)
        if not title or len(title) < 5:
            continue
        if title.lower() in {"jobs", "careers", "apply", "view job"}:
            continue

        clean = _clean_url(abs_url)
        if clean in seen:
            continue
        seen.add(clean)

        ctx_node = a
        context = title
        for _ in range(5):
            parent = ctx_node.parent
            if parent is None:
                break
            text = parent.get_text(" ", strip=True)
            peer_links = parent.find_all("a", href=True)
            peer_jobs = sum(1 for p in peer_links if href_predicate(urljoin(base_url, p["href"])))
            if peer_jobs > 2 or len(text) > 420:
                break
            ctx_node = parent
            context = text

        deadline = parse_deadline(context)
        jobs.append(
            Job(
                title=title,
                url=clean,
                source=source,
                company=_guess_company_from_context(title, context),
                snippet=context[:500],
                location=_guess_location(context),
                deadline_raw=deadline.isoformat() if deadline else None,
                region=region,
                priority=priority,
                needs_enrich=True,
            )
        )
    return jobs


def _search_pages(
    urls: list[str],
    source: str,
    predicate: Callable[[str], bool],
    *,
    region: str = "kenya",
    priority: int = 50,
    transform: Optional[Callable[[Job], None]] = None,
) -> tuple[list[Job], list[str]]:
    """Fetch several listing pages, tolerate individual page failures."""
    all_jobs: list[Job] = []
    seen: set[str] = set()
    errors: list[str] = []
    for url in urls:
        try:
            html = _get(url).text
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url} ({type(exc).__name__})")
            log.warning("%s page failed %s: %s", source, url, exc)
            continue
        batch = _anchor_jobs(html, url, source, predicate, region=region, priority=priority)
        if not batch and not re.search(r"no (?:matching |current |open )?(?:jobs|vacancies|positions)|0 jobs", html, re.I):
            errors.append(f"{url} (listing structure unrecognised)")
        for job in batch:
            if job.url in seen:
                continue
            seen.add(job.url)
            if transform:
                transform(job)
            all_jobs.append(job)
    return all_jobs, errors


# ---------------------------------------------------------------------------
# Kenyan boards
# ---------------------------------------------------------------------------
def fetch_jobwebkenya() -> tuple[list[Job], Optional[str]]:
    try:
        jobs = _jobs_from_rss("https://jobwebkenya.com/feed/", "JobWebKenya")
        log.info("JobWebKenya: %d raw items", len(jobs))
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        log.exception("JobWebKenya failed")
        return [], f"JobWebKenya scan failed — {exc}"


def fetch_corporatestaffing() -> tuple[list[Job], Optional[str]]:
    feeds = [
        "https://www.corporatestaffing.co.ke/category/insurance-jobs-in-kenya/feed/",
        "https://www.corporatestaffing.co.ke/category/banking-jobs-in-kenya/feed/",
    ]
    jobs: list[Job] = []
    errors: list[str] = []
    seen: set[str] = set()
    for feed in feeds:
        try:
            for job in _jobs_from_rss(feed, "Corporate Staffing"):
                if job.url not in seen:
                    seen.add(job.url)
                    jobs.append(job)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
            log.warning("Corporate Staffing feed failed %s: %s", feed, exc)
    log.info("Corporate Staffing: %d raw items", len(jobs))
    return jobs, f"Corporate Staffing partial failure: {errors[0]}" if errors else None


def fetch_careerpointkenya() -> tuple[list[Job], Optional[str]]:
    try:
        jobs = _jobs_from_rss(
            "https://www.careerpointkenya.co.ke/feed/", "Career Point Kenya"
        )
        log.info("Career Point Kenya: %d raw items", len(jobs))
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        log.exception("Career Point Kenya failed")
        return [], f"Career Point Kenya scan failed — {exc}"


def fetch_jobskenya() -> tuple[list[Job], Optional[str]]:
    try:
        jobs = _jobs_from_rss(
            "https://www.jobsinkenya.co.ke/feed/", "Jobs in Kenya"
        )
        log.info("Jobs in Kenya: %d raw items", len(jobs))
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        log.exception("Jobs in Kenya failed")
        return [], f"Jobs in Kenya scan failed — {exc}"


def fetch_myjobmag() -> tuple[list[Job], Optional[str]]:
    queries = [
        "pensions", "pension+consultant", "actuarial", "insurance", "risk", "compliance", "investment",
        "underwriting", "claims", "data+analyst", "quantitative",
    ]
    urls = ["https://www.myjobmag.co.ke/"] + [
        f"https://www.myjobmag.co.ke/search/jobs?q={q}" for q in queries
    ]

    def pred(u: str) -> bool:
        p = urlparse(u)
        return p.netloc.endswith("myjobmag.co.ke") and "/job/" in p.path

    jobs, errors = _search_pages(urls, "MyJobMag", pred)
    log.info("MyJobMag: %d raw items (%d page errors)", len(jobs), len(errors))
    if not jobs:
        return [], f"MyJobMag scan returned 0 listings — check HTML structure ({errors[:1]})"
    return jobs, f"{len(errors)} listing page(s) failed: {errors[0]}" if errors else None


def fetch_brightermonday() -> tuple[list[Job], Optional[str]]:
    queries = ["pensions", "pension+consultant", "actuarial", "insurance", "risk", "compliance", "investment", "underwriting"]
    urls = [f"https://www.brightermonday.co.ke/jobs?q={q}" for q in queries]

    def pred(u: str) -> bool:
        p = urlparse(u)
        return "brightermonday.co.ke" in p.netloc and "/listings/" in p.path

    jobs, errors = _search_pages(urls, "BrighterMonday", pred)
    log.info("BrighterMonday: %d raw items (%d page errors)", len(jobs), len(errors))
    if not jobs:
        return [], f"BrighterMonday scan returned 0 listings — check HTML structure ({errors[:1]})"
    return jobs, f"{len(errors)} listing page(s) failed: {errors[0]}" if errors else None


def fetch_brightermonday_uganda() -> tuple[list[Job], Optional[str]]:
    queries = ["pensions", "actuarial", "insurance", "risk"]
    urls = [f"https://www.brightermonday.co.ug/jobs?q={q}" for q in queries]

    def pred(u: str) -> bool:
        p = urlparse(u)
        return "brightermonday.co.ug" in p.netloc and "/listings/" in p.path

    jobs, errors = _search_pages(
        urls, "BrighterMonday Uganda", pred, region="east_africa", priority=40
    )
    log.info("BrighterMonday Uganda: %d raw items (%d page errors)", len(jobs), len(errors))
    if not jobs:
        return [], "BrighterMonday Uganda returned 0 listings — check HTML structure"
    return jobs, f"{len(errors)} listing page(s) failed: {errors[0]}" if errors else None


def fetch_fuzu() -> tuple[list[Job], Optional[str]]:
    """Manual diagnostic only: blocked by Cloudflare in the latest check."""
    urls = ["https://www.fuzu.com/kenya/job", "https://www.fuzu.com/kenya/jobs"]
    all_jobs: list[Job] = []
    seen: set[str] = set()
    last_err: Optional[str] = None
    for url in urls:
        try:
            resp = _session().get(url, timeout=TIMEOUT)
            if resp.status_code == 403 or "Just a moment" in resp.text[:500]:
                last_err = "Cloudflare challenge (403)"
                continue
            resp.raise_for_status()
            html = resp.text
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
            continue

        def pred(u: str) -> bool:
            p = urlparse(u)
            return "fuzu.com" in p.netloc and "/job" in p.path.lower()

        for job in _anchor_jobs(html, url, "Fuzu", pred):
            if job.url in seen:
                continue
            seen.add(job.url)
            all_jobs.append(job)

    if all_jobs:
        log.info("Fuzu: %d raw items", len(all_jobs))
        return all_jobs, None
    msg = f"Fuzu scan failed — check manually ({last_err or 'no listings'})"
    log.warning(msg)
    return [], msg


def fetch_campusbiz() -> tuple[list[Job], Optional[str]]:
    urls = [
        "https://campusbiz.co.ke/careers/jobs-in-kenya/",
        "https://campusbiz.co.ke/careers/jobs-in-kenya/entry-level/",
    ]

    def pred(u: str) -> bool:
        p = urlparse(u)
        return "campusbiz.co.ke" in p.netloc and "/careers/vacancy/" in p.path

    def transform(job: Job) -> None:
        job.title = re.sub(
            r"\s+Closing\s+(today|tomorrow).*$", "", job.title, flags=re.I
        ).strip()
        if not job.company:
            job.company = company_from_title(job.title)

    jobs, errors = _search_pages(urls, "CampusBiz", pred, transform=transform)
    log.info("CampusBiz: %d raw items (%d page errors)", len(jobs), len(errors))
    if not jobs:
        return [], "CampusBiz scan returned 0 listings — check HTML structure"
    return jobs, f"{len(errors)} listing page(s) failed: {errors[0]}" if errors else None


def fetch_icpak() -> tuple[list[Job], Optional[str]]:
    """ICPAK's dashboard proxies BrighterMonday finance listings."""
    try:
        url = "https://www.icpak.com/jobs/"
        html = _get(url).text

        def pred(u: str) -> bool:
            p = urlparse(u)
            return "/listings/" in p.path and "brightermonday" in p.netloc

        jobs = _anchor_jobs(html, url, "ICPAK", pred, priority=60)
        for job in jobs:
            job.title = re.sub(r"\s+in\s+[A-Za-z .'-]+$", "", job.title).strip()
        log.info("ICPAK: %d raw items", len(jobs))
        if not jobs:
            return [], "ICPAK scan returned 0 listings — check HTML structure"
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        log.exception("ICPAK failed")
        return [], f"ICPAK scan failed — {exc}"


# ---------------------------------------------------------------------------
# Employer career pages (verified live listings)
# ---------------------------------------------------------------------------
def fetch_madison() -> tuple[list[Job], Optional[str]]:
    url = "https://www.madison.co.ke/careers/"
    try:
        html = _get(url).text

        def pred(u: str) -> bool:
            p = urlparse(u)
            return bool(re.match(r"^/careers/[a-z0-9-]+/?$", p.path))

        jobs = _anchor_jobs(html, url, "Madison Insurance", pred, priority=10)
        for job in jobs:
            job.company = "Madison Insurance"
        log.info("Madison Insurance: %d raw items", len(jobs))
        if not jobs:
            # A reachable page with the careers grid but no cards means there
            # are simply no open vacancies right now — not a broken scraper.
            if "careers-dept" in html or "careers-col" in html:
                log.info("Madison Insurance: page OK, no current vacancies")
                return [], None
            return [], "Madison Insurance structure changed — no job cards found"
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        log.exception("Madison Insurance failed")
        return [], f"Madison Insurance scan failed — {exc}"


def fetch_ncba() -> tuple[list[Job], Optional[str]]:
    url = "https://ncbagroup.com/careers/join-our-team/"
    try:
        html = _get(url).text

        def pred(u: str) -> bool:
            p = urlparse(u)
            return "ncbagroup.com" in p.netloc and p.path.startswith("/blog/job/")

        jobs = _anchor_jobs(html, url, "NCBA Group", pred, priority=10)
        for job in jobs:
            job.company = "NCBA Group"
            job.title = re.sub(r"\s+Posted on\s+.*$", "", job.title, flags=re.I).strip()
        log.info("NCBA Group: %d raw items", len(jobs))
        if not jobs:
            if re.search(r"no (?:current |open )?(?:vacancies|positions|jobs)", html, re.I):
                log.info("NCBA Group: page OK, no current vacancies")
                return [], None
            return [], "NCBA Group structure changed — no job cards found"
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        log.exception("NCBA Group failed")
        return [], f"NCBA Group scan failed — {exc}"


# ---------------------------------------------------------------------------
# Remote job APIs
# ---------------------------------------------------------------------------
# Official specialist pages, checked against their actual public HTML.
def _official_links(url: str, name: str, path: str, *, empty_text: str = ""):
    try:
        response = _get(url)
        html = response.text
        records = structured_jobs(html, response.url, name)
        if records:
            for record in records:
                record.company = record.company or name
                record.priority = 10
            return records, None
        jobs = _anchor_jobs(html, response.url, name,
                            lambda u: urlparse(u).netloc == urlparse(response.url).netloc
                            and urlparse(u).path.startswith(path)
                            and urlparse(u).path.rstrip("/") != path.rstrip("/"), priority=10)
        soup = BeautifulSoup(html, "html.parser")
        for job in jobs:
            job.company = name
            anchor = soup.find("a", href=lambda href: href and urljoin(response.url, href) == job.url)
            heading = anchor.find(["h2", "h3", "h4"]) if anchor else None
            if heading:
                job.title = heading.get_text(" ", strip=True)
                job.snippet = anchor.get_text(" ", strip=True)
        if jobs:
            return jobs, None
        if empty_text and re.search(empty_text, _strip_html(html), re.I):
            return [], None
        return [], f"{name} listing structure unrecognised — check manually"
    except Exception as exc:
        return [], f"{name} scan failed — {exc}"


def fetch_task():
    return _official_links("https://www.actuarieskenya.or.ke/careers",
                           "Actuarial Society of Kenya", "/careers/",
                           empty_text=r"no (?:open roles|vacancies)")


def fetch_octagon():
    return _official_links("https://www.octagonafrica.com/job-openings/",
                           "Octagon Africa", "/join-our-team/",
                           empty_text=r"no (?:jobs|openings|vacancies) (?:found|available)")


def fetch_jubilee():
    return _official_links("https://jubileeinsurance.com/ke/careers/",
                           "Jubilee Insurance", "/ke/career/")


def fetch_actserv():
    return _official_links("https://actserv-africa.com/careers",
                           "ACTSERV", "/careers/", empty_text=r"no open roles right now")


def fetch_zamara():
    return _official_links("https://zamaragroup.com/ke/about/careers",
                           "Zamara", "/ke/about/careers/",
                           empty_text=r"no vacancies listed at the moment")


def parse_public_portal(html: str, url: str, name: str) -> tuple[list[Job], Optional[str]]:
    """Parse RBA's public embedded dataset or CMA's server-rendered vacancy table.

    Never touches login, employee records or administrative endpoints.
    """
    soup = BeautifulSoup(html, "html.parser")
    table = next((t for t in soup.find_all("table")
                  if "Job Title" in t.get_text(" ", strip=True)
                  and "Deadline" in t.get_text(" ", strip=True).replace("DeadLine", "Deadline")), None)
    if table is None:
        return [], f"{name}: public vacancy table missing — structure changed"
    jobs = []
    if name == "Retirement Benefits Authority":
        match = re.search(r"var\s+dataSet\s*=\s*(\[.*?\]);", html, re.S)
        if not match:
            return [], f"{name}: public vacancy dataset missing"
        try:
            rows = json.loads(match.group(1))
        except ValueError:
            return [], f"{name}: public vacancy dataset format changed"
        for row in rows:
            if not isinstance(row, list) or len(row) < 6:
                return jobs, f"{name}: malformed vacancy row"
            title, ref, terms, deadline = map(str, (row[1], row[2], row[3], row[5]))
            link = urljoin(url, "/site/jobdescription?") + urlencode({"id": ref})
            parsed = parse_deadline("Deadline: " + _strip_html(deadline))
            jobs.append(Job(_strip_html(title), link, name, company=name, location="Kenya",
                            snippet="Employment type: " + _strip_html(terms), reference=ref,
                            deadline_raw=parsed.isoformat() if parsed else None, priority=10))
    else:
        for row in table.find_all("tr"):
            cells = row.find_all("td")
            if not cells:
                continue
            if len(cells) < 3:
                return jobs, f"{name}: malformed vacancy row"
            anchor = row.find("a", href=True)
            if not anchor or not anchor["href"] or anchor["href"].startswith(("javascript:", "#")):
                return jobs, f"{name}: vacancy has no public details link"
            deadline = parse_deadline("Deadline: " + cells[2].get_text(" ", strip=True))
            jobs.append(Job(cells[0].get_text(" ", strip=True), urljoin(url, anchor["href"]), name,
                            company=name, location="Kenya", snippet=cells[1].get_text(" ", strip=True),
                            deadline_raw=deadline.isoformat() if deadline else None, priority=10))
    return jobs, None


def _public_portal(url: str, name: str):
    try:
        return parse_public_portal(_get(url).text, url, name)
    except Exception as exc:
        return [], f"{name} scan failed — {exc}"


def fetch_rba():
    return _public_portal("https://recruitment.rba.go.ke/", "Retirement Benefits Authority")


def fetch_cma():
    return _public_portal("https://hrmis.cma.or.ke/Jobpostings/IndexJobPosting", "Capital Markets Authority")


def _remote_job(
    *,
    title: str,
    url: str,
    source: str,
    company: Optional[str],
    description: str,
    location: str,
    published: Optional[str] = None,
    priority: int = 30,
) -> Job:
    return Job(
        title=title,
        url=_clean_url(url),
        source=source,
        company=company,
        snippet=_strip_html(description)[:500],
        description=_text_from_html(description)[:MAX_DESCRIPTION_CHARS],
        location=location or "",
        published=published,
        region="global_remote",
        priority=priority,
        needs_enrich=False,
    )


def fetch_remotive() -> tuple[list[Job], Optional[str]]:
    queries = [
        "https://remotive.com/api/remote-jobs?search=pension",
        "https://remotive.com/api/remote-jobs?category=finance",
        "https://remotive.com/api/remote-jobs?search=actuarial",
        "https://remotive.com/api/remote-jobs?search=insurance",
        "https://remotive.com/api/remote-jobs?search=risk",
        "https://remotive.com/api/remote-jobs?search=investment",
        "https://remotive.com/api/remote-jobs?search=underwriting",
        "https://remotive.com/api/remote-jobs?search=compliance",
    ]
    jobs: list[Job] = []
    seen: set[str] = set()
    errors = 0
    for url in queries:
        try:
            data = _get_json(url)
        except Exception as exc:  # noqa: BLE001
            errors += 1
            log.warning("Remotive query failed %s: %s", url, exc)
            continue
        for item in data.get("jobs", []):
            link = item.get("url") or ""
            if not link or link in seen:
                continue
            seen.add(link)
            jobs.append(
                _remote_job(
                    title=item.get("title", ""),
                    url=link,
                    source="Remotive",
                    company=item.get("company_name"),
                    description=item.get("description", ""),
                    location=item.get("candidate_required_location", ""),
                    published=item.get("publication_date"),
                )
            )
    log.info("Remotive: %d raw items (%d query errors)", len(jobs), errors)
    return jobs, f"{errors} remote feed query failures" if errors else None


def fetch_himalayas() -> tuple[list[Job], Optional[str]]:
    url = "https://himalayas.app/jobs/api?limit=100"
    try:
        data = _get_json(url)
        jobs: list[Job] = []
        for item in data.get("jobs", []):
            link = item.get("applicationLink") or item.get("guid") or ""
            if not link:
                continue
            restrictions = item.get("locationRestrictions") or []
            location = ", ".join(restrictions) if isinstance(restrictions, list) else str(restrictions)
            jobs.append(
                _remote_job(
                    title=item.get("title", ""),
                    url=link,
                    source="Himalayas",
                    company=item.get("companyName"),
                    description=item.get("description", ""),
                    location=location,
                    published=str(item.get("pubDate", "")),
                )
            )
        log.info("Himalayas: %d raw items", len(jobs))
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        log.exception("Himalayas failed")
        return [], f"Himalayas scan failed — {exc}"


def fetch_remoteok() -> tuple[list[Job], Optional[str]]:
    try:
        data = _get_json("https://remoteok.com/api")
        jobs: list[Job] = []
        for item in data:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            link = item.get("apply_url") or item.get("url") or ""
            if not link:
                continue
            jobs.append(
                _remote_job(
                    title=item.get("position", ""),
                    url=link,
                    source="RemoteOK",
                    company=item.get("company"),
                    description=item.get("description", ""),
                    location=item.get("location", ""),
                    published=item.get("date"),
                )
            )
        log.info("RemoteOK: %d raw items", len(jobs))
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        log.exception("RemoteOK failed")
        return [], f"RemoteOK scan failed — {exc}"


def fetch_jobicy() -> tuple[list[Job], Optional[str]]:
    queries = [
        "https://jobicy.com/api/v2/remote-jobs?count=50&industry=finance",
        "https://jobicy.com/api/v2/remote-jobs?count=50&tag=risk",
        "https://jobicy.com/api/v2/remote-jobs?count=50&tag=actuarial",
    ]
    jobs: list[Job] = []
    seen: set[str] = set()
    errors = 0
    for url in queries:
        try:
            data = _get_json(url)
        except Exception as exc:  # noqa: BLE001
            errors += 1
            log.warning("Jobicy query failed %s: %s", url, exc)
            continue
        for item in data.get("jobs", []):
            link = item.get("url") or ""
            if not link or link in seen:
                continue
            seen.add(link)
            jobs.append(
                _remote_job(
                    title=item.get("jobTitle", ""),
                    url=link,
                    source="Jobicy",
                    company=item.get("companyName"),
                    description=item.get("jobDescription", ""),
                    location=item.get("jobGeo", ""),
                    published=item.get("pubDate"),
                )
            )
    log.info("Jobicy: %d raw items (%d query errors)", len(jobs), errors)
    return jobs, f"{errors} remote feed query failures" if errors else None


# ---------------------------------------------------------------------------
# ATS boards (Greenhouse / Lever / Workable / SmartRecruiters / Ashby)
# ---------------------------------------------------------------------------
def _ats_greenhouse(token: str, name: str) -> tuple[list[Job], Optional[str]]:
    try:
        data = _get_json(
            f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        )
        jobs = []
        for item in data.get("jobs", []):
            location = (item.get("location") or {}).get("name", "")
            jobs.append(
                _remote_job(
                    title=item.get("title", ""),
                    url=item.get("absolute_url", ""),
                    source=name,
                    company=name,
                    description=item.get("content", ""),
                    location=location,
                    published=item.get("updated_at"),
                    priority=15,
                )
            )
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        return [], f"{name} (Greenhouse) scan failed — {exc}"


def _ats_lever(token: str, name: str) -> tuple[list[Job], Optional[str]]:
    try:
        data = _get_json(f"https://api.lever.co/v0/postings/{token}?mode=json")
        jobs = []
        for item in data:
            cats = item.get("categories") or {}
            jobs.append(
                _remote_job(
                    title=item.get("text", ""),
                    url=item.get("hostedUrl", ""),
                    source=name,
                    company=name,
                    description=item.get("descriptionPlain") or item.get("description", ""),
                    location=cats.get("location", ""),
                    published=str(item.get("createdAt", "")),
                    priority=15,
                )
            )
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        return [], f"{name} (Lever) scan failed — {exc}"


def _ats_workable(subdomain: str, name: str) -> tuple[list[Job], Optional[str]]:
    try:
        data = _get_json(
            f"https://apply.workable.com/api/v1/widget/accounts/{subdomain}?details=true"
        )
        jobs = []
        for item in data.get("jobs", []):
            jobs.append(
                _remote_job(
                    title=item.get("title", ""),
                    url=item.get("url") or item.get("shortlink", ""),
                    source=name,
                    company=name,
                    description=item.get("description", ""),
                    location=", ".join(
                        filter(None, [item.get("city"), item.get("country")])
                    ),
                    published=item.get("published_on"),
                    priority=15,
                )
            )
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        return [], f"{name} (Workable) scan failed — {exc}"


def _ats_smartrecruiters(company: str, name: str) -> tuple[list[Job], Optional[str]]:
    try:
        data = _get_json(
            f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100"
        )
        jobs = []
        for item in data.get("content", []):
            loc = item.get("location") or {}
            jobs.append(
                _remote_job(
                    title=item.get("name", ""),
                    url=f"https://jobs.smartrecruiters.com/{company}/{item.get('id', '')}",
                    source=name,
                    company=name,
                    description=item.get("jobAd", {}).get("sections", {}).get("jobDescription", {}).get("text", ""),
                    location=", ".join(filter(None, [loc.get("city"), loc.get("country")])),
                    published=item.get("releasedDate"),
                    priority=15,
                )
            )
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        return [], f"{name} (SmartRecruiters) scan failed — {exc}"


def _ats_ashby(board: str, name: str) -> tuple[list[Job], Optional[str]]:
    try:
        data = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
        jobs = []
        for item in data.get("jobs", []):
            jobs.append(
                _remote_job(
                    title=item.get("title", ""),
                    url=item.get("jobUrl", ""),
                    source=name,
                    company=name,
                    description=item.get("descriptionPlain") or item.get("descriptionHtml", ""),
                    location=item.get("location", ""),
                    published=item.get("publishedAt"),
                    priority=15,
                )
            )
        return jobs, None
    except Exception as exc:  # noqa: BLE001
        return [], f"{name} (Ashby) scan failed — {exc}"


def _make_ats_fetcher(kind: str, token: str, name: str):
    impl = {
        "greenhouse": _ats_greenhouse,
        "lever": _ats_lever,
        "workable": _ats_workable,
        "smartrecruiters": _ats_smartrecruiters,
        "ashby": _ats_ashby,
    }[kind]

    def fetcher() -> tuple[list[Job], Optional[str]]:
        jobs, err = impl(token, name)
        log.info("%s (%s): %d raw items", name, kind, len(jobs))
        return jobs, err

    fetcher.__name__ = f"fetch_ats_{kind}_{token}".replace("-", "_")
    return fetcher


# Verified live boards only. Add new tokens here after testing them.
ATS_BOARDS = [
    ("lever", "oliverwyman", "Oliver Wyman"),
]


# ---------------------------------------------------------------------------
# Manual-only sources (documented, never claimed as automated)
# ---------------------------------------------------------------------------
MANUAL_SOURCES = [
    {"name": "Fuzu", "category": "Job board", "region": "Kenya", "url": "https://www.fuzu.com/kenya/jobs", "note": "HTTP 403 challenge on 2026-11-29; disabled automated scanning, no bypass attempted"},
    {"name": "IFoA / The Actuary Jobs", "category": "Professional board", "region": "Global", "url": "https://www.theactuaryjobs.com/jobs/", "note": "HTTP 403 on 2026-11-29; manual only; many roles require UK eligibility"},
    {"name": "SOA Job Center", "category": "Professional board", "region": "Global", "url": "https://jobs.soa.org/", "note": "HTTP 403 challenge on 2026-11-29; not bypassed"},
    {"name": "Actuarial Careers Inc.", "category": "Specialist recruiter", "region": "Global", "url": "https://www.actuarialcareers.com/remote/", "note": "Public descriptions but basket-only application flow; mostly North America, remote eligibility requires review"},
    {"name": "Kenya Moja", "category": "Job board", "region": "Kenya", "url": "https://www.kenyamoja.com/jobs", "note": "HTTP 403 on 2026-11-29; not bypassed"},
    {"name": "Summit Recruitment", "category": "Recruiter", "region": "Kenya", "url": "https://www.summitrecruitment-search.com/jobs/", "note": "Connection failed on 2026-11-29; no reliable extraction verified"},
    {"name": "Britam", "category": "Insurer", "region": "Kenya", "url": "https://britam.com/careers/", "note": "Static careers page; vacancies not machine-readable"},
    {"name": "Old Mutual Kenya", "category": "Insurer", "region": "Kenya", "url": "https://www.oldmutual.co.ke/careers/", "note": "Careers page returns 404; roles usually posted on BrighterMonday"},
    {"name": "CIC Insurance Group", "category": "Insurer", "region": "Kenya", "url": "https://www.cic.co.ke/careers/", "note": "Connection timeouts from CI"},
    {"name": "ICEA LION", "category": "Insurer", "region": "Kenya", "url": "https://www.icealion.com/", "note": "Careers path returns 404"},
    {"name": "APA Insurance", "category": "Insurer", "region": "Kenya", "url": "https://www.apainsurance.org/", "note": "Careers page gateway timeout"},
    {"name": "AAR Insurance", "category": "Insurer", "region": "Kenya", "url": "https://www.aar.co.ke/", "note": "TLS certificate verification failure"},
    {"name": "GA Insurance", "category": "Insurer", "region": "Kenya", "url": "https://www.gainsurance.co.ke/", "note": "DNS failure"},
    {"name": "Liberty Kenya", "category": "Insurer", "region": "Kenya", "url": "https://www.liberty.co.ke/", "note": "Cloudflare 403"},
    {"name": "SanlamAllianz Kenya", "category": "Insurer", "region": "Kenya", "url": "https://ke.sanlamallianz.com/life-insurance/about/careers", "note": "Static careers page"},
    {"name": "Kenya Reinsurance", "category": "Reinsurer", "region": "Kenya", "url": "https://www.kenyare.co.ke/", "note": "Careers path returns 404"},
    {"name": "Africa Re", "category": "Reinsurer", "region": "Africa", "url": "https://www.africa-re.com/", "note": "Careers path returns 404"},
    {"name": "ZEP-RE", "category": "Reinsurer", "region": "Africa", "url": "https://zep-re.com/about-us/careers/", "note": "Static careers page"},
    {"name": "Equity Group", "category": "Bank", "region": "Kenya", "url": "https://equitygroupholdings.com/ke/careers", "note": "JavaScript-only shell"},
    {"name": "KCB Group", "category": "Bank", "region": "Kenya", "url": "https://kcbgroup.com/careers/", "note": "Cloudflare 403"},
    {"name": "Absa Kenya", "category": "Bank", "region": "Kenya", "url": "https://www.absa.africa/absaafrica/careers/", "note": "Redirects to group site"},
    {"name": "Standard Chartered Kenya", "category": "Bank", "region": "Kenya", "url": "https://www.sc.com/ke/careers/", "note": "Redirects to global careers"},
    {"name": "Co-operative Bank", "category": "Bank", "region": "Kenya", "url": "https://www.co-opbank.co.ke/careers/", "note": "Static careers page"},
    {"name": "I&M Group", "category": "Bank", "region": "Kenya", "url": "https://www.imbankgroup.com/careers/", "note": "Cloudflare 403"},
    {"name": "Stanbic Kenya", "category": "Bank", "region": "Kenya", "url": "https://www.standardbank.co.ke/", "note": "DNS failure"},
    {"name": "Insurance Regulatory Authority", "category": "Regulator", "region": "Kenya", "url": "https://www.ira.go.ke/index.php/careers", "note": "Careers page has no machine-readable listings"},
    {"name": "Central Bank of Kenya", "category": "Regulator", "region": "Kenya", "url": "https://www.centralbank.go.ke/careers/", "note": "Cloudflare 403"},
    {"name": "NSSF Kenya", "category": "Public sector", "region": "Kenya", "url": "https://www.nssf.or.ke/careers", "note": "Static page; no anchors"},
    {"name": "Public Service Commission", "category": "Public sector", "region": "Kenya", "url": "https://psckjobs.go.ke/", "note": "JavaScript application; no public API"},
    {"name": "KNBS", "category": "Public sector", "region": "Kenya", "url": "https://www.knbs.or.ke/", "note": "TLS certificate verification failure"},
    {"name": "LinkedIn", "category": "Manual search", "region": "Global", "url": LINKEDIN_MANUAL_URL, "note": "Not scraped (ToS); pre-filled search link"},
    {"name": "Careerjet Kenya", "category": "Aggregator", "region": "Kenya", "url": "https://www.careerjet.co.ke/", "note": "Returns a consent shell to bots"},
    {"name": "Jooble Kenya", "category": "Aggregator", "region": "Kenya", "url": "https://ke.jooble.org/", "note": "DNS failure"},
    {"name": "UN Jobs Kenya", "category": "Aggregator", "region": "Kenya", "url": "https://unjobs.org/duty_stations/kenya", "note": "Cloudflare 403"},
    {"name": "Impactpool", "category": "Aggregator", "region": "Global", "url": "https://www.impactpool.org/countries/kenya", "note": "Cloudflare 403"},
    {"name": "ReliefWeb", "category": "Aggregator", "region": "Global", "url": "https://reliefweb.int/jobs?search%5Bcountry%5D=Kenya", "note": "API requires an approved appname"},
]


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
SOURCE_SPECS: list[SourceSpec] = [
    SourceSpec("ACTSERV", fetch_actserv, "kenya", 10),
    SourceSpec("Zamara", fetch_zamara, "kenya", 10),
    SourceSpec("Octagon Africa", fetch_octagon, "kenya", 10),
    SourceSpec("Actuarial Society of Kenya", fetch_task, "kenya", 10),
    SourceSpec("Jubilee Insurance", fetch_jubilee, "kenya", 10),
    SourceSpec("Retirement Benefits Authority", fetch_rba, "kenya", 10),
    SourceSpec("Capital Markets Authority", fetch_cma, "kenya", 10),
    SourceSpec("JobWebKenya", fetch_jobwebkenya, "kenya", 50),
    SourceSpec("Corporate Staffing", fetch_corporatestaffing, "kenya", 50),
    SourceSpec("Career Point Kenya", fetch_careerpointkenya, "kenya", 50),
    SourceSpec("Jobs in Kenya", fetch_jobskenya, "kenya", 50),
    SourceSpec("MyJobMag", fetch_myjobmag, "kenya", 50),
    SourceSpec("BrighterMonday", fetch_brightermonday, "kenya", 50),
    SourceSpec("BrighterMonday Uganda", fetch_brightermonday_uganda, "east_africa", 40),
    SourceSpec("CampusBiz", fetch_campusbiz, "kenya", 55),
    SourceSpec("ICPAK", fetch_icpak, "kenya", 60),
    SourceSpec("Madison Insurance", fetch_madison, "kenya", 10),
    SourceSpec("NCBA Group", fetch_ncba, "kenya", 10),
    SourceSpec("Remotive", fetch_remotive, "global_remote", 30, False),
    SourceSpec("Himalayas", fetch_himalayas, "global_remote", 30, False),
    SourceSpec("RemoteOK", fetch_remoteok, "global_remote", 30, False),
    SourceSpec("Jobicy", fetch_jobicy, "global_remote", 30, False),
] + [
    SourceSpec(name, _make_ats_fetcher(kind, token, name), "global_remote", 15, False)
    for kind, token, name in ATS_BOARDS
]

# Backwards-compatible name used by older code/tests.
SOURCE_FETCHERS = [(spec.name, spec.fetcher) for spec in SOURCE_SPECS]


def structured_jobs(html: str, base_url: str, source: str) -> list[Job]:
    """Extract public schema.org JobPosting data, including graph/list forms."""
    soup = BeautifulSoup(html, "html.parser")
    records = []
    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            kind = value.get("@type", [])
            if "JobPosting" in ([kind] if isinstance(kind, str) else kind):
                records.append(value)
            else:
                for item in value.values():
                    if isinstance(item, (list, dict)):
                        walk(item)
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            walk(json.loads(script.string or script.get_text()))
        except (TypeError, ValueError):
            continue
    jobs = []
    for item in records:
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        org = item.get("hiringOrganization") or {}
        if isinstance(org, list):
            org = org[0] if org else {}
        place = item.get("jobLocation") or {}
        if isinstance(place, list):
            place = place[0] if place else {}
        address = place.get("address", {}) if isinstance(place, dict) else {}
        location = ", ".join(str(address[k]) for k in ("addressLocality", "addressRegion", "addressCountry")
                             if address.get(k)) if isinstance(address, dict) else str(address)
        if item.get("jobLocationType") == "TELECOMMUTE":
            eligible = item.get("applicantLocationRequirements") or []
            if isinstance(eligible, dict):
                eligible = [eligible]
            countries = [v.get("name", "") for v in eligible if isinstance(v, dict)]
            location = "Remote " + (", ".join(countries) or location)
        identifier = item.get("identifier") or {}
        ref = identifier.get("value", "") if isinstance(identifier, dict) else str(identifier)
        description = _text_from_html(item.get("description", ""))
        employment = item.get("employmentType", "")
        if isinstance(employment, list):
            employment = ", ".join(employment)
        if employment:
            description += "\nEmployment type: " + employment.replace("_", "-")
        jobs.append(Job(title, urljoin(base_url, item.get("url") or base_url), source,
                        company=org.get("name") if isinstance(org, dict) else str(org),
                        description=description, location=location,
                        deadline_raw=str(item.get("validThrough", ""))[:10] or None,
                        published=item.get("datePosted"), reference=str(ref),
                        needs_enrich=not bool(description)))
    return jobs


def fetch_description(url: str, max_chars: int = MAX_DESCRIPTION_CHARS, *, job: Optional[Job] = None) -> str:
    """Retrieve vacancy content; challenge, removed and non-HTML pages fail closed."""
    try:
        response = _get(url)
        if "pdf" in response.headers.get("Content-Type", "").lower() or urlparse(url).path.lower().endswith(".pdf"):
            return ""  # PDF-only sources stay manual; never parse binary data as HTML.
        html = response.text
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup.select("nav, footer, header, aside, form, script:not([type='application/ld+json']), style, select, .related-jobs, .similar-jobs"):
            tag.decompose()
        visible = soup.get_text(" ", strip=True)
        if re.search(r"just a moment|verify you are human|access denied|job (?:is )?no longer available|"
                     r"position has been filled|vacancy (?:is )?closed", visible, re.I):
            return ""
        if job is not None and soup.title:
            employer = company_from_title(soup.title.get_text(" ", strip=True).split("|")[0])
            if employer and _is_noisy_company(job.company, job.title):
                job.company = employer
        records = structured_jobs(html, url, "detail")
        if records:
            detail = records[0]
            if job is not None:
                for name in ("company", "location", "deadline_raw", "published", "reference"):
                    value = getattr(detail, name)
                    if value:
                        setattr(job, name, value)
            if detail.description:
                return detail.description[:max_chars]
        for tag in soup.select("script, style"):
            tag.decompose()
        article = soup.select_one(".job-description, #job-description, .job_description, .awsm-job-content, .entry-content, article, main")
        return _text_from_html(str(article or soup), max_chars)
    except Exception as exc:  # noqa: BLE001
        log.warning("Description fetch failed for %s: %s", url, type(exc).__name__)
        return ""
