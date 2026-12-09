from __future__ import annotations

import hashlib
import html
import re
from typing import Any

import pandas as pd

from fx import FXSnapshot, resolve_currency_code

PERIOD_MULTIPLIERS: dict[str, float] = {
    "hourly": 2080.0,
    "hour": 2080.0,
    "hr": 2080.0,
    "daily": 260.0,
    "day": 260.0,
    "weekly": 52.0,
    "week": 52.0,
    "wk": 52.0,
    "fortnightly": 26.0,
    "biweekly": 26.0,
    "monthly": 12.0,
    "month": 12.0,
    "mo": 12.0,
    "yearly": 1.0,
    "annual": 1.0,
    "annually": 1.0,
    "year": 1.0,
    "yr": 1.0,
    "pa": 1.0,
    "p.a.": 1.0,
    "lpa": 100_000.0,
}

# Broad, domain-agnostic skill catalog (auto-extended at runtime with user search queries)
COMMON_SKILLS: list[str] = [
    "Python", "Java", "C#", ".NET", ".NET MAUI", "Xamarin", "JavaScript", "TypeScript",
    "React", "Angular", "Vue", "Next.js", "Node.js", "Go", "Rust", "Kotlin", "Swift",
    "Flutter", "React Native", "C++", "PHP", "Ruby", "SQL", "PostgreSQL", "MySQL",
    "MongoDB", "Redis", "Snowflake", "Spark", "Kafka", "Airflow", "dbt",
    "AWS", "Azure", "GCP", "Docker", "Kubernetes", "Terraform", "CI/CD", "GitHub Actions",
    "GraphQL", "REST", "gRPC", "Microservices", "Blazor", "ASP.NET", "Django", "FastAPI",
    "Spring Boot", "PyTorch", "TensorFlow", "LLM", "RAG", "LangChain",
    "Figma", "Product Management", "Agile", "Scrum", "Salesforce", "SAP", "Power BI", "Tableau",
]

# Regex patterns for parsing free-text salaries safely
LPA_PATTERN = re.compile(
    r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:[-–to]+\s*(\d+(?:\.\d+)?))?\s*(?:lpa|lakhs?\s*(?:p\.?a\.?|per\s*annum)?|lacs?\s*(?:p\.?a\.?|per\s*annum)?)\b",
    re.IGNORECASE,
)

CURRENCY_SALARY_PATTERN = re.compile(
    r"(?P<curr>US\$|CA\$|AU\$|C\$|A\$|S\$|USD|EUR|GBP|INR|CAD|AUD|SGD|AED|CHF|Rs\.?|₹|\$|€|£)\s*"
    r"(?P<min>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<min_k>[kK])?"
    r"(?:\s*(?:-|–|—|to)\s*(?:US\$|CA\$|AU\$|C\$|A\$|S\$|USD|EUR|GBP|INR|CAD|AUD|SGD|AED|CHF|Rs\.?|₹|\$|€|£)?\s*"
    r"(?P<max>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<max_k>[kK])?)?"
    r"(?:\s*(?:/|per\s+)?(?P<period>hour|hr|day|week|wk|month|mo|year|yr|annum|p\.?a\.?))?",
    re.IGNORECASE,
)

EXP_PATTERN = re.compile(
    r"\b(\d{1,2})\s*(?:\+|(?:-|–|to)\s*(\d{1,2}))?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:relevant\s+|work\s+|hands[- ]on\s+)?(?:experience|exp)\b",
    re.IGNORECASE,
)

# Personio-style experience buckets: lt-1, 1-2, 2-5, 5-7, 7-10, 10-15, gt-15
EXP_BUCKET_PATTERN = re.compile(r"\b(lt|gt)?-?(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\b", re.IGNORECASE)

NOTICE_PERIOD_PATTERN = re.compile(
    r"(?:notice\s+period|notice)\s*[:\-–]?\s*(\d+\s*(?:day|week|month)s?|immediate|negotiable|serving)"
    r"|immediate\s+joiner"
    r"|can\s+join\s+immediately"
    r"|serving\s+(?:notice|your\s+notice)",
    re.IGNORECASE,
)

EDUCATION_PATTERN = re.compile(
    r"\b(ph\.?d\.?|doctorate|master'?s?|mba|b\.?tech\.?|bachelor'?s?|b\.?e\.?|b\.?sc\.?|m\.?tech\.?|m\.?sc\.?|b\.e\.|higher\s+secondary)\b",
    re.IGNORECASE,
)

DEADLINE_PATTERN = re.compile(
    r"(?:apply\s+by|last\s+date\s+to\s+apply|application\s+deadline|closing\s+date)\s*[:\-–]?\s*([A-Za-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
    re.IGNORECASE,
)

REQUIRED_SECTION_PATTERN = re.compile(
    r"(?im)^\s*(?:requirements?|qualifications?|must[-\s]?haves?|what\s+you'?ll\s+need|who\s+you\s+are|skills\s+and\s+experience|minimum\s+qualifications?)\b[^\n]*"
)
PREFERRED_SECTION_PATTERN = re.compile(
    r"(?im)^\s*(?:preferred|nice[-\s]?to[-\s]?have|bonus|plus|ideally|desired)\b[^\n]*"
)


def clean_html_to_text(raw: Any) -> str:
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return ""
    text = html.unescape(str(raw))
    text = re.sub(r"<(br|p|div|li|h[1-6])[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _normalize_period(raw_period: str | None) -> str:
    if not raw_period or pd.isna(raw_period):
        return "yearly"
    key = str(raw_period).strip().lower().replace("per ", "").replace("/", "")
    for token, _ in PERIOD_MULTIPLIERS.items():
        if token in key:
            if token in ("hourly", "hour", "hr"):
                return "hourly"
            if token in ("daily", "day"):
                return "daily"
            if token in ("weekly", "week", "wk"):
                return "weekly"
            if token in ("fortnightly", "biweekly"):
                return "fortnightly"
            if token in ("monthly", "month", "mo"):
                return "monthly"
            if token == "lpa":
                return "lpa"
            return "yearly"
    return "yearly"


def _infer_period_from_magnitude(amount: float, currency: str, explicit_period: str | None) -> str:
    """Safeguard when APIs omit pay period (e.g., $65 is hourly, $120000 is yearly, ₹18 is LPA)."""
    if explicit_period and str(explicit_period).strip():
        period = _normalize_period(explicit_period)
        if currency == "INR" and period == "yearly" and 1 <= amount <= 250:
            return "lpa"
        return period

    if currency == "INR":
        if 1 <= amount <= 250:
            return "lpa"
        if 15_000 <= amount <= 250_000:
            return "monthly"
        return "yearly"

    # Non-INR major currencies (USD/EUR/GBP/CAD/AUD/SGD/CHF)
    if 8 <= amount <= 400:
        return "hourly"
    if 400 < amount <= 1500:
        return "daily"
    if 1500 < amount <= 18_000:
        return "monthly"
    return "yearly"


def _parse_salary_from_text(text: str, default_currency: str | None = None) -> dict[str, Any] | None:
    if not text:
        return None

    # 1. Check Indian LPA syntax first (e.g., "12 - 20 LPA", "18 Lakhs p.a.")
    m_lpa = LPA_PATTERN.search(text)
    if m_lpa:
        lo = float(m_lpa.group(1))
        hi = float(m_lpa.group(2)) if m_lpa.group(2) else lo
        if 0.5 <= lo <= 300 and hi >= lo:
            return {
                "min_salary": lo * 100_000,
                "max_salary": hi * 100_000,
                "currency": "INR",
                "interval": "yearly",
                "raw_match": m_lpa.group(0).strip(),
            }

    # 2. Check general currency salary patterns (skipping funding/revenue strings)
    for match in CURRENCY_SALARY_PATTERN.finditer(text):
        start, end = match.span()
        surrounding = text[max(0, start - 35): min(len(text), end + 35)].lower()
        if any(noise in surrounding for noise in ("funding", "raised", "series ", "valuation", "revenue", "arr", "million", "billion")):
            continue

        curr = resolve_currency_code(match.group("curr"), fallback=default_currency)
        if not curr:
            continue

        lo = float(match.group("min").replace(",", ""))
        hi = float(match.group("max").replace(",", "")) if match.group("max") else lo

        if match.group("min_k"):
            lo *= 1_000
        if match.group("max_k"):
            hi *= 1_000
        elif match.group("min_k") and not match.group("max_k") and hi < 1_000:
            hi *= 1_000

        period = _infer_period_from_magnitude(max(lo, hi), curr, match.group("period"))

        # Plausibility bounds to avoid matching arbitrary numbers (years, counts, phone numbers)
        mult = PERIOD_MULTIPLIERS.get(period, 1.0)
        annual_check = hi * mult
        if curr == "INR":
            if not (120_000 <= annual_check <= 50_000_000):
                continue
        else:
            if not (6_000 <= annual_check <= 1_000_000):
                continue

        return {
            "min_salary": lo,
            "max_salary": hi,
            "currency": curr,
            "interval": period,
            "raw_match": match.group(0).strip(),
        }

    return None


def _convert_to_annual_inr(amount: float | None, currency: str | None, interval: str | None, fx: FXSnapshot) -> float | None:
    if amount is None or pd.isna(amount) or amount <= 0:
        return None
    curr = resolve_currency_code(currency, fallback="USD") or "USD"
    rate = fx.rates_to_inr.get(curr)
    if not rate:
        return None
    period = _infer_period_from_magnitude(float(amount), curr, interval)
    mult = PERIOD_MULTIPLIERS.get(period, 1.0)
    return round(float(amount) * mult * rate)


def infer_work_mode(is_remote: Any, location: str, title: str, description: str) -> str:
    if is_remote is True or str(is_remote).strip().lower() == "true":
        return "Remote"
    blob = f"{location} {title}".lower()
    if any(k in blob for k in ("remote", "work from home", "wfh", "anywhere", "distributed")):
        return "Remote"
    if "hybrid" in blob:
        return "Hybrid"
    if "hybrid" in description[:600].lower():
        return "Hybrid"
    if any(k in description[:600].lower() for k in ("100% remote", "fully remote", "remote-first")):
        return "Remote"
    return "On-site / Unspecified"


def infer_seniority(raw_level: Any, title: str) -> str:
    if raw_level and not pd.isna(raw_level) and str(raw_level).strip().lower() not in ("", "any", "none", "not applicable"):
        return str(raw_level).strip().title()
    t = title.lower()
    if any(k in t for k in ("intern", "trainee", "apprentice")):
        return "Internship"
    if any(k in t for k in ("vp", "vice president", "cto", "ceo", "chief", "head of", "director")):
        return "Executive / Director"
    if any(k in t for k in ("manager", "engineering manager")):
        return "Manager"
    if any(k in t for k in ("principal", "staff", "architect", "lead", "tech lead")):
        return "Lead / Staff / Principal"
    if any(k in t for k in ("senior", "sr.", "sr ", "iii", "iv")):
        return "Senior"
    if any(k in t for k in ("junior", "jr.", "jr ", "entry", "fresher", "associate", " i ")):
        return "Entry / Junior"
    return "Mid / Unspecified"


def infer_employment_type(raw_type: Any, title: str, description: str) -> str:
    blob = f"{raw_type or ''} {title}".lower()
    if any(k in blob for k in ("contract", "contractor", "freelance", "c2c", "b2b")):
        return "Contract / Freelance"
    if "part" in blob and "time" in blob:
        return "Part-Time"
    if "intern" in blob:
        return "Internship"
    if any(k in blob for k in ("full", "permanent", "regular")):
        return "Full-Time"
    if "full-time" in description[:800].lower() or "full time" in description[:800].lower():
        return "Full-Time"
    return "Unspecified"


def extract_experience(raw_exp: Any, text: str) -> tuple[int | None, int | None, str]:
    """Return (min_years, max_years, display_text). Handles ranges like
    '3-5 years', '5+ years', 'minimum 2 years', and bucket tokens (lt-1, gt-15)."""
    if raw_exp and not pd.isna(raw_exp) and str(raw_exp).strip():
        raw = str(raw_exp).strip()
        m_range = re.search(r"(\d{1,2})\s*[-–]\s*(\d{1,2})", raw)
        if m_range:
            lo, hi = int(m_range.group(1)), int(m_range.group(2))
            return lo, hi, raw
        m = re.search(r"(\d{1,2})", raw)
        if m:
            val = int(m.group(1))
            if re.search(r"gt|above|over|more than|exceeding", raw.lower()):
                return val, None, raw
            if re.search(r"lt|below|under|less than|up to", raw.lower()):
                return None, val, raw
            return val, val, raw
        return None, None, raw

    m = EXP_PATTERN.search(text)
    if m:
        lo = int(m.group(1))
        hi = m.group(2)
        if hi:
            return lo, int(hi), f"{lo}-{hi} yrs"
        if "+" in m.group(0):
            return lo, None, f"{lo}+ yrs"
        return lo, lo, f"{lo} yrs"

    # Bucket-style ranges (e.g. Personio "yearsOfExperience: lt-1 / 5-7 / gt-15")
    if re.search(r"\b(?:years?\s+of\s+)?(?:experience|exp)\b", text[:2000], re.I):
        m_bucket = EXP_BUCKET_PATTERN.search(text)
        if m_bucket:
            prefix = (m_bucket.group(1) or "").lower()
            lo = m_bucket.group(2)
            hi = m_bucket.group(3)
            if lo and hi:
                return int(lo), int(hi), f"{lo}-{hi} yrs"
            if prefix == "lt":
                return None, int(lo), f"<{lo} yrs"
            if prefix == "gt":
                return int(lo), None, f">{lo} yrs"
    return None, None, ""


def extract_notice_period(text: str) -> str:
    m = NOTICE_PERIOD_PATTERN.search(text)
    if not m:
        return ""
    raw = (m.group(1) or "").strip().lower()
    if not raw:
        raw = "immediate" if "immediate" in m.group(0).lower() or "immediately" in m.group(0).lower() else "serving notice"
    return raw[:60]


def _section_spans(text: str, pattern: re.Pattern) -> list[tuple[int, int]]:
    """Return (start, end) char spans for sections introduced by a header regex."""
    spans = []
    matches = list(pattern.finditer(text))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        spans.append((m.start(), min(end, m.start() + 4000)))
    return spans


def extract_required_nice_skills(title: str, description: str, user_terms: list[str]) -> tuple[list[str], list[str]]:
    """Split catalog skills into must-have vs nice-to-have using JD section structure.
    Skills found under 'preferred/bonus' headers → nice; elsewhere → must.
    Falls back to all-must when no preferred section is detected."""
    blob = f" {title} {description} "
    catalog = list(dict.fromkeys(COMMON_SKILLS + user_terms))
    found_skills = [
        s for s in catalog
        if re.search(rf"(?<!\w){re.escape(s)}(?!\w)", blob, flags=re.IGNORECASE)
    ]
    if not found_skills:
        return [], []

    preferred_spans = _section_spans(description, PREFERRED_SECTION_PATTERN)
    if not preferred_spans:
        return found_skills[:15], []

    must, nice = [], []
    for skill in found_skills:
        pat = rf"(?<!\w){re.escape(skill)}(?!\w)"
        in_preferred = any(
            re.search(pat, description[p_start:p_end], re.I)
            for p_start, p_end in preferred_spans
        )
        (nice if in_preferred else must).append(skill)
    return must[:15], nice[:10]


def extract_education(text: str) -> str:
    matches = {m.group(0).lower() for m in EDUCATION_PATTERN.finditer(text)}
    if not matches:
        return ""
    # Prefer the most senior degree mentioned
    for pref in ("phd", "doctorate", "ph.d", "master", "mba", "m.tech", "m.sc", "bachelor", "b.tech", "b.sc", "b.e", "higher secondary"):
        for m in matches:
            if pref in m:
                return m.title().replace("P.H.D", "PhD").replace("B.E", "B.E").replace("M.B.A", "MBA")
    return sorted(matches)[0].title()


def extract_relocation(text: str, location: str) -> str:
    if re.search(r"relocation\s+(?:assistance|support|package|allowance)", text, re.I):
        return "Relocation assistance offered"
    if re.search(r"willing\s+to\s+relocate|must\s+be\s+willing\s+to\s+relocate|open\s+to\s+relocation", text, re.I):
        return "Relocation required"
    if re.search(r"no\s+relocation", text, re.I):
        return "No relocation"
    return ""


def extract_visa_note(text: str) -> str:
    if re.search(r"visa\s+sponsorship\s+(?:is\s+)?(?:available|provided|offered)", text, re.I):
        return "Sponsorship available"
    if re.search(r"we\s+(?:do\s+not|don't)\s+sponsor|no\s+visa\s+sponsorship|unable\s+to\s+sponsor", text, re.I):
        return "No sponsorship"
    if re.search(r"must\s+be\s+(?:legally\s+)?authorized\s+to\s+work|work\s+authorization\s+required|right\s+to\s+work", text, re.I):
        return "Work authorization required"
    if re.search(r"citizens?\s+only|us\s+citizens?\s+only|security\s+clearance", text, re.I):
        return "Citizenship/clearance required"
    return ""


JOB_FUNCTION_BUCKETS: dict[str, tuple[str, ...]] = {
    "Engineering": ("engineer", "developer", "software", "devops", "sre", "backend", "frontend", "fullstack", "full-stack", "mobile", "ios", "android", "data engineer", "ml engineer", "ai engineer", "platform", "infrastructure", "architect"),
    "Data & Analytics": ("data scientist", "data analyst", "analytics", "business intelligence", "bi ", "machine learning", "ml ", "ai ", "research scientist"),
    "Product": ("product manager", "product owner", "program manager", "project manager", "scrum master"),
    "Design": ("designer", "ux", "ui", "user research", "product design", "graphic"),
    "Sales & Marketing": ("sales", "marketing", "account executive", "business development", "growth", "seo", "content", "brand", "demand gen"),
    "Operations": ("operations", "ops ", "supply chain", "logistics", "procurement", "facilities"),
    "Finance": ("finance", "accountant", "accounting", "financial analyst", "fp&a", "controller", "audit", "treasury"),
    "HR & People": ("hr ", "human resources", "recruiter", "talent", "people ops", "people operations", "payroll", "learning and development", "l&d"),
    "Customer Success": ("customer success", "customer support", "support engineer", "customer experience", "cx "),
    "Legal & Compliance": ("legal", "counsel", "attorney", "compliance", "privacy", "paralegal"),
    "Executive": ("ceo", "cto", "cfo", "coo", "chief", "vice president", "vp ", "head of", "director", "gm ", "general manager"),
}


def extract_job_function(title: str, text: str) -> str:
    blob = f"{title} {text[:1500]}".lower()
    for func, keywords in JOB_FUNCTION_BUCKETS.items():
        if any(k in blob for k in keywords):
            return func
    return ""


BENEFIT_PATTERNS: dict[str, str] = {
    "Health insurance": r"health\s+(?:insurance|coverage|benefits?)",
    "Dental/Vision": r"(dental|vision)\s+(?:insurance|coverage|benefits?)",
    "401(k)/Retirement": r"401\(?k\)?|retirement\s+(?:plan|benefits?|savings)|pension",
    "Equity/Stock": r"equity|stock\s+options?|rsus?|espp",
    "Remote stipend": r"remote\s+(?:stipend|allowance|budget)|home\s+office\s+(?:stipend|budget|allowance)",
    "Learning budget": r"learning\s+(?:budget|stipend|allowance)|education\s+(?:budget|assistance|reimbursement)|training\s+budget",
    "Flexible hours": r"flexible\s+(?:hours|schedule|work)|flextime",
    "Unlimited PTO": r"unlimited\s+(?:pto|vacation|leave|time\s+off)",
    "Parental leave": r"parental\s+leave|maternity|paternity",
    "Wellness": r"wellness\s+(?:program|benefits?|stipend)|gym\s+(?:membership|stipend)",
    "Relocation": r"relocation\s+(?:assistance|package|support)",
}


def extract_benefits(text: str) -> str:
    found = [name for name, pat in BENEFIT_PATTERNS.items() if re.search(pat, text, re.I)]
    return ", ".join(found[:8])


def extract_deadline(text: str, date_posted: str) -> str:
    m = DEADLINE_PATTERN.search(text)
    if m:
        return m.group(1).strip()[:40]
    if date_posted:
        try:
            from datetime import datetime, timedelta
            d = datetime.strptime(date_posted[:10], "%Y-%m-%d")
            return (d + timedelta(days=30)).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def extract_skills(existing_tags: list[str], title: str, description: str, user_terms: list[str]) -> list[str]:
    found = {t.strip() for t in existing_tags if t and str(t).strip()}
    blob = f" {title} {description} "
    catalog = list(dict.fromkeys(COMMON_SKILLS + user_terms))
    for skill in catalog:
        escaped = re.escape(skill)
        if re.search(rf"(?<!\w){escaped}(?!\w)", blob, flags=re.IGNORECASE):
            found.add(skill)
    return sorted(found)[:15]


def _norm_loc(location: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (location or "").lower())


def make_job_fingerprint(company: str, title: str, url: str, location: str = "") -> str:
    c = re.sub(r"[^a-z0-9]", "", (company or "").lower())
    t = re.sub(r"[^a-z0-9]", "", (title or "").lower())
    loc = _norm_loc(location)
    key = f"{c}|{t}|{loc}" if (c and t) else (url or "").strip().lower()
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def enrich_and_deduplicate(
    raw_jobs: list[dict[str, Any]],
    fx: FXSnapshot,
    target_monthly_inr: float,
    user_terms: list[str],
) -> pd.DataFrame:
    if not raw_jobs:
        return pd.DataFrame()

    target_annual_inr = target_monthly_inr * 12.0
    enriched_rows: list[dict[str, Any]] = []

    for job in raw_jobs:
        title = str(job.get("title") or "").strip()
        company = str(job.get("company") or "Unknown Company").strip()
        location = str(job.get("location") or "").strip()
        desc_text = clean_html_to_text(job.get("description"))
        raw_salary_text = str(job.get("salary_text") or "").strip()

        min_sal = job.get("min_salary")
        max_sal = job.get("max_salary")
        currency = resolve_currency_code(job.get("currency"))
        interval = job.get("interval")
        salary_source = "undisclosed"
        original_display = raw_salary_text

        # Tier 1: Structured salary fields from board/API
        has_structured = (min_sal is not None and not pd.isna(min_sal) and float(min_sal) > 0) or (
            max_sal is not None and not pd.isna(max_sal) and float(max_sal) > 0
        )
        if has_structured:
            salary_source = "structured"
            if not currency:
                currency = "INR" if ("india" in location.lower() or job.get("source") == "naukri") else "USD"
            if not original_display:
                lo_s = f"{float(min_sal):,.0f}" if min_sal and not pd.isna(min_sal) else ""
                hi_s = f"{float(max_sal):,.0f}" if max_sal and not pd.isna(max_sal) else ""
                rng = f"{lo_s} - {hi_s}".strip(" -")
                original_display = f"{currency} {rng} ({_infer_period_from_magnitude(float(max_sal or min_sal), currency, interval)})"
        else:
            # Tier 2: Parse raw salary_text string
            parsed = _parse_salary_from_text(raw_salary_text)
            if parsed:
                salary_source = "salary_text"
            else:
                # Tier 3: Parse description body dynamically
                default_curr = "INR" if "india" in location.lower() else None
                parsed = _parse_salary_from_text(desc_text, default_currency=default_curr)
                if parsed:
                    salary_source = "description_parsed"

            if parsed:
                min_sal = parsed["min_salary"]
                max_sal = parsed["max_salary"]
                currency = parsed["currency"]
                interval = parsed["interval"]
                original_display = original_display or parsed["raw_match"]

        min_inr_yr = _convert_to_annual_inr(min_sal, currency, interval, fx)
        max_inr_yr = _convert_to_annual_inr(max_sal, currency, interval, fx)
        est_annual_inr = max_inr_yr or min_inr_yr
        est_monthly_inr = round(est_annual_inr / 12.0) if est_annual_inr else None
        est_lpa = round(est_annual_inr / 100_000.0, 2) if est_annual_inr else None
        fx_rate_used = fx.rates_to_inr.get(currency) if currency else None

        if est_annual_inr is None:
            salary_status = "2 - Undisclosed (Verify)"
        elif est_annual_inr >= target_annual_inr:
            salary_status = "1 - Meets Target"
        else:
            salary_status = "3 - Below Target"

        min_exp_yrs, max_exp_yrs, exp_text = extract_experience(job.get("experience"), desc_text)
        skills = extract_skills(job.get("tags") or [], title, desc_text, user_terms)
        must_skills, nice_skills = extract_required_nice_skills(title, desc_text, user_terms)
        work_mode = infer_work_mode(job.get("is_remote"), location, title, desc_text)
        seniority = infer_seniority(job.get("seniority"), title)
        emp_type = infer_employment_type(job.get("job_type"), title, desc_text)
        notice_period = extract_notice_period(desc_text)
        education = extract_education(desc_text)
        relocation = extract_relocation(desc_text, location)
        visa_note = extract_visa_note(desc_text)
        job_function = extract_job_function(title, desc_text)
        benefits = extract_benefits(desc_text)
        apply_deadline = extract_deadline(desc_text, str(job.get("date_posted") or ""))

        job_url = str(job.get("job_url") or "").strip()
        apply_url = str(job.get("apply_url") or job_url).strip()

        enriched_rows.append(
            {
                "job_id": make_job_fingerprint(company, title, job_url, location),
                "source": str(job.get("source") or "unknown"),
                "search_query": str(job.get("search_query") or ""),
                "title": title,
                "company": company,
                "company_url": str(job.get("company_url") or ""),
                "company_logo": str(job.get("company_logo") or ""),
                "company_industry": str(job.get("company_industry") or ""),
                "company_rating": job.get("company_rating"),
                "location": location or "Not specified",
                "timezone_info": str(job.get("timezone_info") or ""),
                "work_mode": work_mode,
                "employment_type": emp_type,
                "seniority": seniority,
                "experience_text": exp_text,
                "min_exp_years": min_exp_yrs,
                "max_exp_years": max_exp_yrs,
                "notice_period": notice_period,
                "must_have_skills": ", ".join(must_skills),
                "nice_to_have_skills": ", ".join(nice_skills),
                "education": education,
                "relocation": relocation,
                "visa_note": visa_note,
                "job_function": job_function,
                "benefits": benefits,
                "apply_deadline": apply_deadline,
                "visa_sponsorship": bool(job.get("visa_sponsorship", False)),
                "skills": ", ".join(skills),
                "salary_status": salary_status,
                "salary_source": salary_source,
                "original_salary": original_display,
                "posted_currency": currency or "",
                "fx_rate_to_inr": fx_rate_used,
                "min_inr_annual": min_inr_yr,
                "max_inr_annual": max_inr_yr,
                "est_annual_inr": est_annual_inr,
                "est_monthly_inr": est_monthly_inr,
                "est_lpa": est_lpa,
                "date_posted": str(job.get("date_posted") or "")[:10],
                "expiry_date": str(job.get("expiry_date") or "")[:10],
                "job_url": job_url,
                "apply_url": apply_url,
                "description": desc_text,
                "relevance": str(job.get("relevance") or "Medium"),
                "also_listed_on": "",
                "sources_count": 1,
            }
        )

    df = pd.DataFrame(enriched_rows)
    if df.empty:
        return df

    # Cross-board smart deduplication: keep the row with richest salary + description
    df["_richness"] = (
        df["est_annual_inr"].notna().astype(int) * 4
        + (df["salary_source"] == "structured").astype(int) * 2
        + (df["description"].str.len() > 200).astype(int) * 2
        + (df["company_logo"].str.len() > 0).astype(int)
    )
    df = df.sort_values(by=["job_id", "_richness", "date_posted"], ascending=[True, False, False])

    merged_rows = []
    for _, group in df.groupby("job_id", sort=False):
        best = group.iloc[0].copy()
        all_sources = list(dict.fromkeys(group["source"].tolist()))
        best["sources_count"] = len(all_sources)
        other_sources = [s for s in all_sources if s != best["source"]]
        best["also_listed_on"] = ", ".join(other_sources)
        merged_rows.append(best)

    result = pd.DataFrame(merged_rows).drop(columns=["_richness"])
    result = result.sort_values(
        by=["salary_status", "est_annual_inr", "date_posted"],
        ascending=[True, False, False],
        na_position="last",
    ).reset_index(drop=True)

    return result