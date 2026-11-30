"""Actuarial career rules engine: matching, seniority, experience, geography,
qualifications and deadline handling.

This module is the single place to tune what the bot looks for. It is
deliberately deterministic — no AI services, no external calls.

Design
------
A vacancy is evaluated in this order:

1.  Seniority      — senior/manager/lead/... are rejected outright.
2.  Early-career   — intern/trainee/attachment/apprenticeship rejected.
3.  Excluded work  — sales, marketing, admin, software dev, ... rejected.
4.  Relevance      — title or primary responsibilities must show a target
                     field and a professional role. Generic pricing needs
                     insurance context; accounting duties remain excluded.
5.  Experience     — a mandatory requirement of 2+ years is rejected;
                     preferred/desirable 2+ years is kept.
6.  Geography      — remote roles restricted to another country are rejected;
                     unclear remote eligibility is kept for review.
7.  Qualifications — actuarial exam requirements never auto-reject; a
                     *required* exam is surfaced as "review".

Anything included gets a category (core / adjacent) plus human-readable
reasons so the scanner can log why a decision was made.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

# ---------------------------------------------------------------------------
# Career categories
# ---------------------------------------------------------------------------
CATEGORY_PENSIONS = "pensions_consulting"
CATEGORY_CORE = "core"
CATEGORY_ADJACENT = "adjacent"

# Pensions consulting takes precedence over other actuarial work. Keep these
# editable rules separate from the wider insurance/risk keyword lists.
PENSION_DOMAIN_KEYWORDS = [
    "pension", "pensions", "retirement benefits", "retirement benefit",
    "defined benefit", "defined-benefit", "defined contribution", "defined-contribution", "post retirement benefits",
    "ias 19", "ias19", "employee benefits valuation",
]
PENSION_CONSULTING_TITLE_KEYWORDS = [
    "consultant", "consulting", "actuary", "actuarial", "valuation",
    "valuations", "modelling", "modeling", "funding", "scheme design",
    "investment strategy", "asset liability", "asset-liability",
]
PENSION_CONSULTING_DUTIES = [
    "pension valuation", "pension valuations", "actuarial valuation", "actuarial valuations",
    "funding valuation", "funding valuations", "scheme funding", "funding advice",
    "scheme design", "benefit design", "benefits design", "employee benefits valuation",
    "investment strategy", "asset allocation", "investment performance review",
    "investment performance monitoring", "asset liability management", "asset-liability management",
    "asset liability modelling", "asset-liability modelling", "asset liability modeling",
    "trustee advice", "advise trustees", "advising trustees", "ias 19", "ias19",
    "pension risk modelling", "pension risk modeling", "defined benefit modelling",
]
PENSION_ADMIN_TITLE_KEYWORDS = [
    "administrator", "administration", "admin", "operations", "support assistant",
    "member services", "contributions", "benefits processing",
]
PENSION_ADMIN_DUTIES = [
    "process contributions", "processing contributions", "reconcile contributions",
    "maintain member records", "maintaining member records", "update member records",
    "member registrations", "process benefit payments", "processing benefit payments",
    "benefit payments", "member enquiries", "routine benefit calculations",
    "scheme administration", "pension administration", "pensions administration",
    "contribution processing", "benefit processing", "member record keeping", "payroll deductions",
]


def pension_focus(title: str, text: str) -> tuple[bool, Optional[str], list[str]]:
    """Return (priority, exclusion, review) based on duties, not employer name.

    Consulting titles can qualify with limited information. Administrative
    titles/duties need active consulting work; forwarding data to actuaries
    alone is not consulting. Mixed substantive roles remain reviewable.
    """
    body = title_body(title)
    duties = re.split(r"\b(?:qualifications|academic requirements|education requirements|"
                      r"who we[’']re looking for)\b", text, flags=re.I)[0]
    heading = re.search(r"\b(?:key responsibilities|responsibilities|job purpose|about the role)\s*:?", duties, re.I)
    if heading:
        duties = duties[heading.end():]
    title_scope = bool(find_keyword_hits(body, PENSION_DOMAIN_KEYWORDS))
    scope = title_scope or bool(find_keyword_hits(duties, PENSION_DOMAIN_KEYWORDS))
    if not scope:
        return False, None, []
    consulting_title = title_scope and bool(find_keyword_hits(body, PENSION_CONSULTING_TITLE_KEYWORDS))
    admin_title = title_scope and bool(find_keyword_hits(body, PENSION_ADMIN_TITLE_KEYWORDS))
    admin_duties = bool(find_keyword_hits(duties, PENSION_ADMIN_DUTIES))
    evidence = []
    for clause in re.split(r"[.;\n]", duties):
        # Do not turn supporting an external actuary's data requests into a
        # valuation/consulting responsibility.
        incidental = re.search(r"\b(?:liais\w* with|coordinat\w* with|(?:supply|suppl\w*|provid\w*|forward\w*|collat\w*|prepar\w*|gather\w*|collect\w*|submit\w*)"
                               r".{0,35}\bdata\b)", clause, re.I)
        if not incidental and (title_scope or find_keyword_hits(clause, PENSION_DOMAIN_KEYWORDS)):
            evidence.extend(find_keyword_hits(clause, PENSION_CONSULTING_DUTIES))
    sales_duties = find_keyword_hits(duties, ["sell pension products", "sales targets", "sales quotas",
                                             "commission based", "client acquisition", "generate new business"])
    if not evidence and ("sell pension products" in sales_duties or len(sales_duties) >= 2):
        return False, "pension sales/business development — consulting work not established", []
    if admin_title or admin_duties:
        if not evidence:
            return False, "routine pension administration — consulting work not established", []
        return True, None, ["mixed pension consulting/administration — confirm consulting is a substantial responsibility"]
    if consulting_title or evidence:
        return True, None, []
    if title_scope:
        return True, None, ["pension consulting scope unconfirmed — verify duties are advisory or actuarial"]
    # Pension products in an insurance company's introduction do not promote
    # an otherwise unrelated actuarial vacancy.
    return False, None, []


# ---------------------------------------------------------------------------
# Target field keywords (matched in the TITLE for relevance)
# ---------------------------------------------------------------------------
CORE_FIELD_KEYWORDS = [
    "actuarial",
    "actuarial science",
    "actuary",
    "actuaries",
    "pension",
    "pensions",
    "retirement benefits",
    "employee benefits",
    "defined benefit",
    "defined contribution",
    "defined-benefit",
    "defined-contribution",
    "ias 19",
    "ias19",
    "reserving",
    "reserves",
    "capital modelling",
    "capital modeling",
    "solvency",
    "ifrs 17",
    "ifrs17",
    "mortality",
    "morbidity",
    "experience investigation",
    "experience investigations",
    "insurance pricing",
    "pricing",
    "actuarial valuation",
    "actuarial valuations",
    "actuarial modelling",
    "actuarial modeling",
    "actuarial consulting",
]

ADJACENT_FIELD_KEYWORDS = [
    "risk",
    "enterprise risk",
    "operational risk",
    "financial risk",
    "credit risk",
    "market risk",
    "insurance risk",
    "risk modelling",
    "risk modeling",
    "risk analytics",
    "compliance",
    "regulatory compliance",
    "regulatory reporting",
    "governance",
    "investment",
    "investments",
    "portfolio",
    "asset management",
    "asset liability",
    "alm",
    "equity research",
    "fixed income",
    "investment research",
    "underwriting",
    "underwriter",
    "reinsurance",
    "claims",
    "claims analysis",
    "insurance",
    "insurance analytics",
    "technical insurance",
    "quantitative",
    "data analyst",
    "data analytics",
    "business intelligence",
    "financial modelling",
    "financial modeling",
    "statistical analysis",
    "predictive modelling",
    "predictive modeling",
    "research analyst",
]

# A field keyword alone is not enough — a role word must also be present.
ROLE_KEYWORDS = [
    "analyst",
    "officer",
    "associate",
    "assistant",
    "consultant",
    "specialist",
    "adviser",
    "advisor",
    "coordinator",
    "administrator",
    "actuary",
    "actuaries",
    "underwriter",
    "researcher",
]

# Adjacent roles must have some finance/insurance context. Without this,
# "Garment Compliance Officer" or "Data Analyst" at a university would pass.
DOMAIN_ANCHOR_KEYWORDS = [
    "insurance",
    "reinsurance",
    "pension",
    "pensions",
    "retirement",
    "bank",
    "banking",
    "financial",
    "finance",
    "investment",
    "asset management",
    "fund",
    "capital market",
    "actuarial",
    "underwriting",
    "claims",
    "credit",
    "microfinance",
    "fintech",
    "regulatory",
    "solvency",
    "ifrs 17",
    "alm",
    "portfolio",
    "treasury",
]

# Titles that are inherently quantitative and do not need extra context.
STRONG_QUANT_TITLE_KEYWORDS = [
    "quantitative",
    "actuarial",
    "financial modelling",
    "financial modeling",
    "risk analytics",
    "insurance analytics",
    "actuarial systems",
]

# Domain signals used to keep adjacent roles relevant. Strong signals are
# decisive on their own; weak ones need corroboration.
STRONG_DOMAIN_KEYWORDS = [
    "insurance",
    "reinsurance",
    "pension",
    "pensions",
    "retirement",
    "actuarial",
    "underwriting",
    "claims",
    "asset management",
    "capital market",
    "solvency",
    "ifrs 17",
    "alm",
    "portfolio",
    "treasury",
    "microfinance",
    "fintech",
    "investment",
    "credit risk",
    "market risk",
    "operational risk",
    "enterprise risk",
    "financial risk",
    "insurance risk",
    "risk analytics",
    "insurance analytics",
]

WEAK_DOMAIN_KEYWORDS = [
    "bank",
    "banking",
    "financial",
    "finance",
    "fund",
    "credit",
    "regulatory",
    "governance",
]

# ---------------------------------------------------------------------------
# Exclusions
# ---------------------------------------------------------------------------
SENIORITY_KEYWORDS = [
    "senior",
    "sr",
    "snr",
    "manager",
    "head",
    "director",
    "chief",
    "principal",
    "lead",
    "supervisor",
    "vice president",
    "vp",
    "general manager",
    "country head",
    "executive",
    "partner",
    "chairman",
    "chairperson",
    "ceo",
    "cfo",
    "coo",
    "cto",
    "board member",
    "deputy manager",
    "assistant manager",
]

EARLY_CAREER_KEYWORDS = [
    "intern",
    "internship",
    "interne",
    "trainee",
    "attachment",
    "industrial attachment",
    "apprentice",
    "apprenticeship",
    "graduate trainee",
    "management trainee",
    "graduate programme",
    "graduate program",
    "graduate scheme",
]

# Rejected regardless of field — these are simply not the target career.
HARD_EXCLUDE_FUNCTIONS = [
    "sales",
    "sales agent",
    "financial advisor",
    "financial adviser",
    "insurance agent",
    "marketing",
    "business development",
    "business dev",
    "pharmacy",
    "pharmacist",
    "clinical",
    "medical officer",
    "doctor",
    "lab technician",
    "legal officer",
    "legal counsel",
    "advocate",
    "human resource",
    "human resources",
    "administrative",
    "administration assistant",
    "admin assistant",
    "office assistant",
    "office administrator",
    "relationship officer",
    "it officer",
    "language specialist",
    "ai trainer",
    "clerical",
    "clerk",
    "receptionist",
    "secretary",
    "customer service",
    "call centre",
    "call center",
    "telesales",
    "telemarketing",
    "driver",
    "nurse",
    "teacher",
    "software engineer",
    "software developer",
    "full stack",
    "frontend",
    "backend",
    "devops",
    "graphic design",
    "social media",
    "data entry",
    "gis",
    "geospatial",
    "geographic information",
    "cleaner",
    "security guard",
    "cook",
    "chef",
]

# If these appear alongside a target field keyword the title is ambiguous
# (e.g. "Audit and Risk Officer") — keep it but flag for manual review.
MIXED_FUNCTION_KEYWORDS = [
    "accounting",
    "accountant",
    "accounts",
    "bookkeeping",
    "bookkeeper",
    "audit",
    "auditor",
    "tax",
    "taxation",
    "payroll",
    "credit control",
    "debt collection",
    "procurement",
    "logistics",
    "human resource",
    "human resources",
    "hr",
    "legal",
    "supply chain",
]

# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------
# A mandatory requirement at or above this many years is rejected.
MAX_MANDATORY_EXPERIENCE_YEARS = 2.0

# Undated listings stay in digests this long after first being seen.
FRESHNESS_DAYS = 14

# Drop URLs from state.json after this many days.
STATE_RETENTION_DAYS = 30

# Vacancies closing within this many calendar days are "closing soon".
CLOSING_SOON_DAYS = 3

# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------
@dataclass
class ExperienceInfo:
    min_years: Optional[float] = None
    max_years: Optional[float] = None
    mandatory: bool = True
    raw: str = ""
    unclear: bool = False

    def label(self) -> str:
        if self.min_years is None:
            return "Not specified"
        if self.max_years is not None and self.max_years != self.min_years:
            base = f"{_fmt_years(self.min_years)}–{_fmt_years(self.max_years)}"
        elif self.mandatory:
            base = f"{_fmt_years(self.min_years)}+"
        else:
            base = _fmt_years(self.min_years)
        return base if self.mandatory else f"{base} (preferred)"


@dataclass
class GeoInfo:
    ok: bool = True
    confirmed: bool = True
    reason: str = ""


@dataclass
class QualificationInfo:
    note: str = "Not specified"
    required: bool = False
    mentions_actuarial_science: bool = False


@dataclass
class Assessment:
    include: bool
    category: Optional[str] = None
    reasons: list[str] = field(default_factory=list)
    review: list[str] = field(default_factory=list)
    experience: str = "Not specified"
    employment_type: str = "Not specified"
    location: str = ""
    work_mode: str = "Not specified"
    exams: str = "Not specified"
    deadline: Optional[date] = None
    title_hits: list[str] = field(default_factory=list)
    field_hits: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip() if isinstance(text, str) else ""


def find_keyword_hits(text: str, keywords: list[str]) -> list[str]:
    """Return keywords present as case-insensitive whole-word phrases."""
    hay = normalize_text(text)
    hits: list[str] = []
    for kw in keywords:
        needle = kw.lower()
        pattern = r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
        if re.search(pattern, hay):
            hits.append(kw)
    return hits


def title_body(title: str) -> str:
    """Strip an embedded employer suffix from board titles.

    Kenyan boards append the employer in a few formats:
      "Actuarial Analyst at CIC Insurance"
      "Investment Officer Job Pioneer Assurance"
      "Risk Analyst Vacancy - Acme"
    Matching on the body avoids treating a company name like
    "Rock Investment Bank" as evidence that an HR role is relevant.
    """
    text = title or ""
    text = re.sub(r"\s+(?:at|@)\s+.+$", "", text, flags=re.I)
    text = re.sub(r"\s+job\s+.+$", "", text, flags=re.I)
    text = re.sub(r"\s+(?:vacancy|vacancies)\s+.+$", "", text, flags=re.I)
    return text.strip() or title


def _fmt_years(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}"


# ---------------------------------------------------------------------------
# Experience extraction
# ---------------------------------------------------------------------------
_NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "eighteen": 18, "twenty": 20, "twenty-four": 24, "twenty four": 24,
}

_NUM = r"(?:\d+(?:\.\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|eighteen|twenty(?:[- ]four)?)"
_YEAR = r"(?:years?|yrs?)"
_MONTH = r"(?:months?|mos?)"

_RANGE_RE = re.compile(rf"({_NUM})\s*(?:\+)?\s*(?:-|to)\s*({_NUM})\s*{_YEAR}\b")
_MIN_RE = re.compile(
    rf"(?:minimum|min\.?|at least|not less than|a minimum of)\s*(?:of\s*)?"
    rf"({_NUM})\s*(?:\+)?\s*{_YEAR}\b"
)
_PLUS_RE = re.compile(rf"({_NUM})\s*\+\s*{_YEAR}\b")
_PLAIN_RE = re.compile(
    rf"({_NUM})\s*(?:\+)?\s*{_YEAR}\b"
    rf"(?:\s*(?:of\s*)?(?:relevant\s+|professional\s+|working\s+|work\s+|hands[- ]on\s+)?experience)?"
)
_MONTHS_RE = re.compile(rf"({_NUM})\s*(?:\+)?\s*{_MONTH}\b")

# Words that mean "this number is not an experience requirement".
_PREFERRED_WORDS = (
    "preferred", "desirable", "desired", "advantage", "added advantage",
    "an advantage", "plus", "asset", "beneficial", "nice to have",
    "not essential", "is a plus",
)
_REQUIRED_WORDS = (
    "minimum", "min.", "at least", "not less than", "required", "requirement",
    "must have", "must possess", "essential", "mandatory", "should have",
    "you have", "you will have",
)
_NOT_EXPERIENCE_BEFORE = re.compile(
    r"(company|firm|organi[sz]ation|established|founded|since|over the past|"
    r"track record|we have|our (?:team|company|history)|history of|"
    r"in business|operating)\s*$",
    re.I,
)
_NOT_EXPERIENCE_AFTER = re.compile(
    r"^\s*(?:contract|fixed[- ]term|programme|program|project|bond|warranty|"
    r"old\b|of age|notice|probation)",
    re.I,
)


def _to_num(token: str) -> Optional[float]:
    token = token.strip().lower()
    if token in _NUM_WORDS:
        return float(_NUM_WORDS[token])
    try:
        return float(token)
    except ValueError:
        return None


def _clause(text: str, start: int, end: int) -> str:
    """Keep modifiers within the requirement's sentence/bullet."""
    left = max(text.rfind(c, 0, start) for c in ".;\n•,") + 1
    stops = [text.find(c, end) for c in ".;\n•,"]
    right = min((n for n in stops if n >= 0), default=len(text))
    return text[left:right]


def extract_experience(text: str) -> ExperienceInfo:
    """Extract the strongest mandatory lower bound, without range overlap."""
    raw = (text or "").lower().replace("–", "-").replace("—", "-")
    raw = re.sub(r"\b(?:" + "|".join(_NUM_WORDS) + r")\s*\((\d+)\)", r"\1", raw)
    raw = re.sub(r"(?<=years)[’']|(?<=months)[’']", " ", raw)
    candidates = []
    occupied = []
    patterns = [(_RANGE_RE, False, True), (_MIN_RE, False, False),
                (_PLUS_RE, False, False), (_PLAIN_RE, False, False),
                (_MONTHS_RE, True, False)]
    for pattern, months, is_range in patterns:
        for m in pattern.finditer(raw):
            start, end = m.span()
            if any(start < b and end > a for a, b in occupied):
                continue
            clause = _clause(raw, start, end)
            if re.search(r"\b(company|firm|we|our organisation|our organization)\b.*"
                         r"\b(has|have|history|operating|established|founded)\b", clause):
                continue
            if (_NOT_EXPERIENCE_BEFORE.search(raw[max(0, start-60):start])
                    or _NOT_EXPERIENCE_AFTER.search(raw[end:end+35])):
                continue
            # Do not confuse a degree duration, age, or company anniversary
            # with experience. Bare numeric requirements remain supported.
            if not (re.search(r"experien|\brequired\b|\bminimum\b|\bat least\b", clause)
                    or normalize_text(raw) == normalize_text(m.group())):
                continue
            lo = _to_num(m.group(1))
            hi = _to_num(m.group(2)) if is_range else None
            if lo is None:
                continue
            if months:
                lo /= 12
                hi = hi / 12 if hi is not None else None
            window_start = max(0, start - 40)
            preference_window = raw[window_start:end + 80]
            preference_clause = _clause(preference_window, start-window_start, end-window_start)
            preferred = bool(re.search(
                r"\b(?:preferred|desirable|desired|nice to have|not essential|"
                r"(?:an? |added )?advantage|beneficial|is a plus|is an asset)\b", preference_clause))
            # A required experience phrase followed by an unrelated preferred
            # skill in the same sentence remains mandatory.
            near = raw[end:end+45]
            if re.match(r"\s*(?:(?:of\s+)?(?:[a-z]+\s+){0,3}experience\s+)?(?:is\s+)?(?:required|mandatory|essential)\b", near):
                preferred = False
            # "minimum ... preferred" is still explicitly optional.
            mandatory = not preferred
            occupied.append((start, end))
            candidates.append((lo, hi, mandatory, m.group()))
    if candidates:
        required = [c for c in candidates if c[2]]
        lo, hi, mandatory, matched = max(required or candidates, key=lambda c: c[0])
        return ExperienceInfo(lo, hi, mandatory, matched[:120])
    no_exp = re.search(r"\bno\s+(?:(?:prior|previous|professional)\s+)*experience\s+"
                       r"(?:is\s+)?(?:required|necessary|needed)\b", raw)
    unclear = not no_exp and bool(re.search(
        r"\b(?:experience\s+(?:is\s+)?(?:required|essential|necessary)|"
        r"(?:relevant|previous|proven|extensive)\s+experience)\b", raw))
    return ExperienceInfo(unclear=unclear,
                          raw="experience required (unquantified)" if unclear else "")


# ---------------------------------------------------------------------------
# Geography
# ---------------------------------------------------------------------------
_ALLOW_GEO = [
    r"\bworldwide\b",
    r"\bworld[- ]wide\b",
    r"\banywhere\b",
    r"\bglobal(?:ly)?\b",
    r"\bwork from anywhere\b",
    r"\bkenya\b",
    r"\beast africa\b",
    r"\bafrica\b",
    r"\bemea\b",
    r"\bsub[- ]saharan\b",
]

_FOREIGN_SPECIFIC = [
    r"\bunited states\b", r"\bu\.s\.\b", r"\busa\b", r"\bus only\b",
    r"\bunited kingdom\b", r"\bu\.k\.\b", r"\buk only\b", r"\bengland\b",
    r"\bscotland\b", r"\bwales\b", r"\bireland\b",
    r"\bcanada\b", r"\baustralia\b", r"\bnew zealand\b",
    r"\beurope(?:an)?\b", r"\beu only\b", r"\beea\b",
    r"\bgermany\b", r"\bfrance\b", r"\bnetherlands\b", r"\bspain\b",
    r"\bportugal\b", r"\bitaly\b", r"\bpoland\b", r"\bsweden\b",
    r"\bnorway\b", r"\bdenmark\b", r"\bswitzerland\b",
    r"\bindia\b", r"\bsingapore\b", r"\bphilippines\b", r"\bjapan\b",
    r"\bbrazil\b", r"\bmexico\b", r"\bargentina\b",
    r"\bsouth africa\b", r"\bnigeria\b", r"\bghana\b", r"\buganda\b",
    r"\btanzania\b", r"\brwanda\b",
]

_HARD_RESTRICTION_PATTERNS = [
    r"\b(?:us|u\.s\.|usa|united states)\s*(?:only|residents?|based|citizens?)\b",
    r"\b(?:uk|united kingdom)\s*(?:only|residents?|based|citizens?)\b",
    r"\b(?:eu|eea|europe)\s*(?:only|residents?|based)\b",
    r"\bmust\s+(?:be\s+)?(?:live|reside|located|based)\s+in\s+(?:the\s+)?"
    r"(?:us|usa|united states|uk|united kingdom|canada|eu|europe|"
    r"australia|india|singapore)\b",
    r"\b(?:right|authori[sz]ation)\s+to\s+work\s+in\s+(?:the\s+)?"
    r"(?:us|usa|united states|uk|united kingdom|canada|eu|europe|"
    r"australia|india|singapore)\b",
    r"\b(?:eligible|authori[sz]ed)\s+to\s+work\s+in\s+(?:the\s+)?"
    r"(?:us|usa|united states|uk|united kingdom|canada|eu|europe|"
    r"australia|india|singapore)\b",
    r"\bmust\s+have\s+(?:existing\s+)?work\s+(?:authori[sz]ation|permit|visa)\b",
    r"\bonly\s+(?:open\s+to|available\s+to)\s+(?:candidates\s+|applicants\s+)?"
    r"(?:based\s+|residing\s+)?in\s+(?:the\s+)?"
    r"(?:us|usa|united states|uk|united kingdom|canada|eu|europe|"
    r"australia|india|singapore)\b",
    r"\bnot\s+(?:available|open)\s+(?:to|for)\s+(?:candidates\s+)?"
    r"(?:outside|international|non-)\b",
    r"\bmandatory\s+relocation\b",
    r"\brelocation\s+(?:to|required)\b",
]


def assess_geography(location: str, text: str, region: str) -> GeoInfo:
    """Source region is a hint, never a substitute for vacancy eligibility."""
    loc = normalize_text(location)
    blob = normalize_text(f"{location} {text}")
    foreign_names = (r"us|usa|united states|uk|united kingdom|canada|eu|europe|"
                     r"australia|india|singapore|uganda|tanzania|rwanda|south africa|"
                     r"nigeria|ghana|germany|france|ireland|netherlands|pakistan")
    explicit = (
        rf"\bmust\s+(?:be\s+)?(?:live|reside|located|based)\s+in\s+(?:the\s+)?(?:{foreign_names})\b",
        rf"\b(?:residents?|citizens?)\s+of\s+(?:the\s+)?(?:{foreign_names})\s+only\b",
        rf"\b(?:{foreign_names})\s+(?:residents?\s+|citizens?\s+)?only\b",
        rf"\b(?:right|authori[sz]ation|permit)\s+to\s+work\s+in\s+(?:the\s+)?(?:{foreign_names})\b",
    )
    # A Kenya work permit is not a foreign restriction.
    restrictions = [p for p in _HARD_RESTRICTION_PATTERNS
                    if "existing" not in p]
    if any(re.search(p, blob) for p in list(explicit) + restrictions):
        return GeoInfo(False, True, "geo-restricted or relocation required")
    applicant = re.search(r"applicant location\s*:?\s*([a-z ]{2,35})", blob)
    if applicant and re.match(rf"(?:{foreign_names})\b", applicant.group(1)):
        return GeoInfo(False, True, "applicant residence restricted outside Kenya")
    mode = detect_work_mode(location, text)
    kenya_loc = bool(re.search(r"\bkenya\b|\bnairobi\b|\bmombasa\b|\bkisumu\b|"
                               r"\bnakuru\b|\beldoret\b", loc))
    foreign_loc = any(re.search(p, loc) for p in _FOREIGN_SPECIFIC)
    if mode in ("On-site", "Hybrid") and not kenya_loc and (foreign_loc or region != "kenya"):
        return GeoInfo(False, True, "requires attendance outside Kenya")
    if foreign_loc and mode != "Remote":
        return GeoInfo(False, True, "foreign location without Kenya remote eligibility")
    if region == "kenya" and not foreign_loc:
        return GeoInfo()
    if kenya_loc:
        return GeoInfo()
    # Confirm eligibility from location scope or explicit hiring language,
    # not an employer's claim to be a global company.
    allowed = bool(re.search(r"\b(worldwide|anywhere|africa|east africa|emea)\b", loc))
    allowed |= bool(re.search(
        r"(?:hire|hiring|applicants?|candidates?|work|open to|eligible|based)"
        r".{0,60}\b(?:kenya|worldwide|anywhere|africa|east africa)\b", blob))
    if allowed and not foreign_loc:
        return GeoInfo()
    if foreign_loc and not allowed:
        return GeoInfo(False, True, "remote role limited to another region")
    return GeoInfo(True, False, "Requires review — remote eligibility unconfirmed")


# ---------------------------------------------------------------------------
# Qualifications / exams
# ---------------------------------------------------------------------------
_ACTUARIAL_BODY_RE = re.compile(
    r"\b(ifoa|institute and faculty of actuaries|society of actuaries|"
    r"\bsoa\b|casualty actuarial society|\bcas\b)\b",
    re.I,
)
_ACTUARIAL_EXAM_RE = re.compile(
    r"\b(actuarial\s+(?:exams?|examinations?|papers?|qualifications?|professional)|"
    r"exam\s+progress|progress(?:ing|ion)?\s+(?:with|through|towards?)\s+"
    r"(?:the\s+)?(?:actuarial\s+)?exams?|part[- ]qualified\s+actuary)\b",
    re.I,
)


def extract_qualifications(text: str) -> QualificationInfo:
    blob = text or ""
    mentions_science = bool(re.search(r"\bactuarial science\b", blob, re.I))
    m = _ACTUARIAL_EXAM_RE.search(blob) or _ACTUARIAL_BODY_RE.search(blob)
    if not m:
        m = re.search(r"\b(?:CFA|FRM|PRM|chartered financial analyst|financial risk manager)\b", blob, re.I)
        if not m:
            return QualificationInfo(mentions_actuarial_science=mentions_science)
        clause = _clause(blob.lower(), *m.span())
        required = any(w in clause for w in _REQUIRED_WORDS) and not any(w in clause for w in _PREFERRED_WORDS)
        return QualificationInfo(f"{m.group().upper()} — {'required' if required else 'preferred/mentioned'}",
                                 required, mentions_science)

    start, end = m.span()
    window = _clause(blob.lower(), start, end)
    required = any(w in window for w in _REQUIRED_WORDS) and not any(
        w in window for w in _PREFERRED_WORDS
    )
    body = ""
    body_match = _ACTUARIAL_BODY_RE.search(window)
    if body_match:
        body = body_match.group(1).upper()
    label = f"{body} actuarial exams" if body else "Actuarial exams"
    note = f"{label} — {'required' if required else 'preferred/mentioned'}"
    return QualificationInfo(
        note=note, required=required, mentions_actuarial_science=mentions_science
    )


# ---------------------------------------------------------------------------
# Employment type / work mode
# ---------------------------------------------------------------------------
def detect_employment_type(text: str) -> str:
    low = normalize_text(text)
    if re.search(r"\bfixed[- ]term\b", low):
        return "Fixed-term contract"
    if re.search(r"\bcontract(?:or)?\b", low) and not re.search(r"\bpermanent\b", low):
        return "Contract"
    if re.search(r"\bpart[- ]time\b", low):
        return "Part-time"
    if re.search(r"\bfull[- ]time\b|\bpermanent\b", low):
        return "Full-time"
    return "Not specified"


def detect_work_mode(location: str, text: str) -> str:
    blob = normalize_text(f"{location} {text[:1500]}")
    if re.search(r"\bhybrid\b", blob):
        return "Hybrid"
    if re.search(r"\bremote\b|\bwork from home\b|\bwfh\b", blob):
        return "Remote"
    if re.search(r"\bon[- ]?site\b|\bin[- ]office\b", blob):
        return "On-site"
    return "Not specified"


# ---------------------------------------------------------------------------
# Core matching
# ---------------------------------------------------------------------------
def exclusion_reason(title: str) -> Optional[str]:
    """Return a human-readable reason the title is out of scope, or None."""
    body = title_body(title)
    hits = find_keyword_hits(body, EARLY_CAREER_KEYWORDS)
    if hits:
        return f"early-career programme ({hits[0]})"
    hits = find_keyword_hits(body, SENIORITY_KEYWORDS)
    if hits:
        return f"senior/managerial role ({hits[0]})"
    hits = find_keyword_hits(body, HARD_EXCLUDE_FUNCTIONS)
    if hits:
        return f"out-of-scope function ({hits[0]})"
    return None


def title_field_hits(title: str) -> tuple[list[str], list[str]]:
    body = title_body(title)
    return (
        find_keyword_hits(body, CORE_FIELD_KEYWORDS),
        find_keyword_hits(body, ADJACENT_FIELD_KEYWORDS),
    )


def prefilter_title(title: str, text: str = "") -> tuple[bool, str]:
    """Cheap title-only gate used before fetching full descriptions."""
    reason = exclusion_reason(title)
    if reason:
        return False, reason
    core, adjacent = title_field_hits(title)
    if not (core or adjacent):
        if re.fullmatch(r"(?:(?:junior|graduate|assistant)\s+)?(?:analyst|consultant|specialist|researcher)",
                        normalize_text(title_body(title))):
            return True, "generic title — assess responsibilities"
        if not (find_keyword_hits(title_body(title), ROLE_KEYWORDS)
                and find_keyword_hits(text, CORE_FIELD_KEYWORDS + STRONG_DOMAIN_KEYWORDS)):
            return False, "no target field in title or responsibilities"
    if not find_keyword_hits(title_body(title), ROLE_KEYWORDS):
        return False, "no target role word in title"
    return True, ""


def assess(
    title: str,
    description: str = "",
    *,
    snippet: str = "",
    location: str = "",
    region: str = "kenya",
    today: Optional[date] = None,
) -> Assessment:
    """Full deterministic assessment of one vacancy."""
    if not isinstance(title, str) or not title.strip():
        return Assessment(False, reasons=["missing or malformed title"])
    text = description if isinstance(description, str) and description else (snippet if isinstance(snippet, str) else "")
    reasons: list[str] = []
    review: list[str] = []

    reason = exclusion_reason(title)
    if reason:
        return Assessment(include=False, reasons=[reason])

    body = title_body(title)
    core_hits, adjacent_hits = title_field_hits(title)
    if not (core_hits or adjacent_hits):
        # A generic professional title can qualify through actual duties.
        # An accounting title mentioning actuarial science as a degree cannot.
        if find_keyword_hits(body, MIXED_FUNCTION_KEYWORDS):
            return Assessment(False, reasons=["primary function outside target careers"])
        duties = re.split(r"\b(?:qualifications|academic requirements|education requirements|who we[’\']re looking for)\b", text, flags=re.I)[0]
        duty_fields = CORE_FIELD_KEYWORDS + ["risk", "compliance", "investment", "portfolio", "underwriting",
                                            "claims analysis", "quantitative", "statistical", "predictive", "data analysis"]
        action = r"\b(?:valuations?|modelling|modeling|reserving|pricing|analys[ei]s|analys[ez]e?|monitor|assess|research|underwriting|calculat[ei]|investigat)"
        parts = [part for part in re.split(r"[.;\n]", duties)
                 if re.search(action, part, re.I) and find_keyword_hits(part, duty_fields)]
        evidence = " ".join(parts)
        core_hits = find_keyword_hits(evidence, [k for k in CORE_FIELD_KEYWORDS if k != "actuarial science"])
        adjacent_hits = find_keyword_hits(evidence, ADJACENT_FIELD_KEYWORDS)
        if not (core_hits or adjacent_hits):
            return Assessment(False, reasons=["no target field in title or responsibilities"])
    role_hits = find_keyword_hits(body, ROLE_KEYWORDS)
    if not role_hits:
        return Assessment(include=False, reasons=["no target role word in title"])

    if core_hits and set(core_hits) <= {"pricing", "reserves"}:
        if not find_keyword_hits(text, ["actuarial", "insurance", "reinsurance", "claims", "pension"]):
            if text:
                return Assessment(False, reasons=["pricing/reserves unrelated to actuarial work"])
            review.append("pricing/reserves context unconfirmed — verify relevance")
    # Employment programmes must not slip through a professional-looking title.
    if re.search(r"(?:employment type|job type|position type)\s*:?\s*"
                 r"(?:internship|trainee|attachment|apprenticeship)", text, re.I):
        return Assessment(False, reasons=["excluded employment programme"])
    pensions, pension_exclusion, pension_review = pension_focus(title, text)
    if pension_exclusion:
        return Assessment(False, reasons=[pension_exclusion])
    review.extend(pension_review)
    category = CATEGORY_PENSIONS if pensions else (CATEGORY_CORE if core_hits else CATEGORY_ADJACENT)
    if category == CATEGORY_ADJACENT:
        # Keep adjacent roles grounded in a finance/insurance context.
        window = text[:3000]
        strong = find_keyword_hits(body, STRONG_DOMAIN_KEYWORDS)
        strong += find_keyword_hits(window, STRONG_DOMAIN_KEYWORDS)
        weak = set(find_keyword_hits(body, WEAK_DOMAIN_KEYWORDS))
        weak |= set(find_keyword_hits(window, WEAK_DOMAIN_KEYWORDS))
        strong_quant = find_keyword_hits(body, STRONG_QUANT_TITLE_KEYWORDS)
        quantitative_degree = bool(re.search(
            r"(?:degree|bachelor|qualification).{0,100}(?:actuarial science|mathematics|statistics|data science|quantitative finance)|"
            r"(?:mathematics|statistics|data science|quantitative finance).{0,40}(?:degree|qualification)", text, re.I))
        quantitative_duties = find_keyword_hits(text, ["statistical analysis", "predictive modelling", "predictive modeling",
                                                     "quantitative analysis", "statistical modelling", "statistical modeling"])
        if not (strong or strong_quant or len(weak) >= 2 or (quantitative_degree and quantitative_duties)):
            unrelated = find_keyword_hits(text, ["garment", "factory safety", "occupational safety", "student enrolment",
                                                  "academic registry", "cybersecurity", "construction safety"])
            if unrelated:
                return Assessment(False, reasons=["no finance/insurance context"])
            if len(text) < 200:
                review.append("industry context unclear — verify relevance")
            else:
                return Assessment(
                    include=False,
                    reasons=["no finance/insurance context"],
                )

    experience = extract_experience(f"{title} {text}")
    if (
        experience.min_years is not None
        and experience.min_years >= MAX_MANDATORY_EXPERIENCE_YEARS
        and experience.mandatory
    ):
        return Assessment(
            include=False,
            experience=experience.label(),
            reasons=[f"requires {experience.label()} experience"],
        )
    if experience.unclear:
        review.append("experience requirement unclear — verify")

    geo = assess_geography(location, text, region)
    if not geo.ok:
        return Assessment(include=False, reasons=[geo.reason or "not accessible from Kenya"])
    if not geo.confirmed:
        review.append(geo.reason or "remote eligibility unconfirmed")

    mixed = find_keyword_hits(body, MIXED_FUNCTION_KEYWORDS)
    if mixed:
        review.append(f"mixed-function title ({mixed[0]}) — confirm primary purpose")

    qualifications = extract_qualifications(text)
    if qualifications.required:
        review.append("professional actuarial exams required — confirm eligibility" if "actuarial" in qualifications.note.lower()
                      else "professional risk/investment qualification required — confirm eligibility")

    if re.search(r"\b(?:business|information|software) systems? analyst\b", body, re.I) and not core_hits:
        review.append("insurance technology role — confirm actuarial relevance and academic eligibility")
    if len(text) < 200:
        review.append("limited description — manual check advised")

    reasons.append(
        "pensions consulting priority match" if category == CATEGORY_PENSIONS else
        "core actuarial match" if category == CATEGORY_CORE else "actuarial-adjacent match"
    )
    if qualifications.mentions_actuarial_science:
        reasons.append("accepts Actuarial Science graduates")

    return Assessment(
        include=True,
        category=category,
        reasons=reasons,
        review=review,
        experience=experience.label(),
        employment_type=detect_employment_type(text),
        location=location,
        work_mode=detect_work_mode(location, text),
        exams=qualifications.note,
        title_hits=role_hits,
        field_hits=core_hits + adjacent_hits,
    )


# ---------------------------------------------------------------------------
# Deadline parsing (kept from the original implementation, extended)
# ---------------------------------------------------------------------------
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def parse_deadline(text: str, today: Optional[date] = None) -> Optional[date]:
    """Best-effort parse of 'Apply by / Deadline / Closing' dates."""
    today = today or date.today()
    if not text:
        return None

    low = normalize_text(text)
    labelled = re.search(
        r"(?:apply\s+by|deadline(?:\s+of\s+this\s+job)?|closing(?:\s+date)?|closes(?:\s+on)?|applications?\s+close)"
        r"\s*:?\s*(?:(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday),?\s+)?"
        r"((?:[a-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})|"
        r"(?:\d{1,2}(?:st|nd|rd|th)?\s+[a-z]{3,9},?\s+\d{4})|(?:\d{4}-\d{2}-\d{2}))", low)
    if labelled:
        try:
            from dateutil.parser import parse
            return parse(labelled.group(1), fuzzy=False).date()
        except (ValueError, OverflowError):
            pass

    if re.search(r"\b(closing today|closes today|deadline today)\b", low):
        return today
    if re.search(r"\b(closing tomorrow|closes tomorrow)\b", low):
        return today + timedelta(days=1)

    m = re.search(
        r"(?:apply\s+by|deadline|closing(?:\s+date)?|closes(?:\s+on)?|"
        r"applications?\s+close)\s*:?\s*"
        r"(\d{1,2})(?:st|nd|rd|th)?\s+"
        r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
        r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
        r"nov(?:ember)?|dec(?:ember)?)"
        r"\.?\s*,?\s*(\d{4})?",
        low,
    )
    if m:
        day = int(m.group(1))
        month_token = m.group(2)
        month = _MONTHS.get(month_token) or _MONTHS.get(month_token[:3])
        if month:
            year = int(m.group(3)) if m.group(3) else today.year
            try:
                d = date(year, month, day)
                if not m.group(3) and d < today - timedelta(days=60):
                    d = date(year + 1, month, day)
                return d
            except ValueError:
                pass

    m = re.search(
        r"(?:apply\s+by|deadline|closing(?:\s+date)?)\s*:?\s*"
        r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})",
        low,
    )
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        day, month = (a, b) if a > 12 or b <= 12 else (b, a)
        if month > 12:
            day, month = b, a
        try:
            return date(y, month, day)
        except ValueError:
            pass

    m = re.search(
        r"(?:apply\s+by|deadline|closing(?:\s+date)?)\s*:?\s*"
        r"(\d{4})-(\d{1,2})-(\d{1,2})",
        low,
    )
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    return None


def publication_date(value: str, today: Optional[date] = None) -> Optional[date]:
    """Parse explicit posting dates and board age labels, never discovery dates."""
    today = today or date.today()
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    low = normalize_text(text)
    if low in ("today", "just now", "posted today") or re.fullmatch(r"(?:posted )?\d+ (?:minutes?|hours?) ago", low):
        return today
    if low in ("yesterday", "posted yesterday"):
        return today - timedelta(days=1)
    relative = re.fullmatch(r"(?:posted )?(?:about )?(\d+|a|an|one|two)\s+(days?|weeks?|months?|years?)\s+ago", low)
    if relative:
        n = {"a": 1, "an": 1, "one": 1, "two": 2}.get(relative[1])
        n = int(relative[1]) if n is None else n
        unit = relative[2].rstrip("s")
        return today - timedelta(days=n * {"day": 1, "week": 7, "month": 30, "year": 365}[unit])
    try:
        if re.fullmatch(r"\d{10}|\d{13}", text):
            from zoneinfo import ZoneInfo
            timestamp = int(text) / (1000 if len(text) == 13 else 1)
            return datetime.fromtimestamp(timestamp, ZoneInfo("Africa/Nairobi")).date()
        # Require a year: do not silently assign this year to an old advert.
        if not re.search(r"\b(?:19|20)\d{2}\b", text) and not re.match(r"(?:19|20)\d{2}-", text):
            return None
        from dateutil.parser import parse
        parsed = parse(text, fuzzy=False)
        if parsed.tzinfo:
            from zoneinfo import ZoneInfo
            parsed = parsed.astimezone(ZoneInfo("Africa/Nairobi"))
        return parsed.date()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def is_expired(deadline: Optional[date], first_seen: date, today: Optional[date] = None) -> bool:
    """Drop if past deadline, else drop if first_seen older than FRESHNESS_DAYS."""
    today = today or date.today()
    if deadline is not None:
        return deadline < today
    return first_seen < today - timedelta(days=FRESHNESS_DAYS)


def days_until(deadline: Optional[date], today: Optional[date] = None) -> Optional[int]:
    if deadline is None:
        return None
    return (deadline - (today or date.today())).days


def is_closing_soon(deadline: Optional[date], today: Optional[date] = None,
                    window: int = CLOSING_SOON_DAYS) -> bool:
    remaining = days_until(deadline, today)
    return remaining is not None and 0 <= remaining <= window


# ---------------------------------------------------------------------------
# Misc helpers
# ---------------------------------------------------------------------------
def company_from_title(title: str) -> Optional[str]:
    """Many Kenyan boards use 'Role at Company' in the title."""
    m = re.search(r"\bat\b\s+(.+)$", title or "", re.I)
    if not m:
        return None
    company = m.group(1).strip(" -\u2013\u2014")
    company = re.sub(r"\s+in\s+[A-Za-z .'-]+$", "", company, flags=re.I).strip()
    return company or None


def normalize_title_for_dedup(title: str) -> str:
    """Normalise a title so the same vacancy across boards collapses."""
    text = normalize_text(title_body(title))
    text = re.sub(r"\bat\b\s+.+$", "", text)          # drop "at Company"
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    text = re.sub(r"\b(job|vacancy|vacancies|position|opportunity|re[- ]?advertisement)\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def iso(d: date) -> str:
    return d.isoformat()


def parse_iso(s: str) -> date:
    return datetime.strptime(s[:10], "%Y-%m-%d").date()
