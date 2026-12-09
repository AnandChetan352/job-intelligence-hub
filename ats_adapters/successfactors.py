from __future__ import annotations

import html
import re
import time
from typing import Any
from urllib.parse import urlparse

from ats_adapters.common import build_session

MAX_PAGES = 50           # 10 jobs/page -> up to ~500 postings per locale
MAX_HTML_PAGES = 40      # legacy RMK /search/ pages, 25 rows/page -> ~1000 jobs
MAX_LOCALES = 4
MAX_DETAIL_FETCHES = 20
LOCALE_RE = re.compile(r"\b[a-z]{2}_[A-Z]{2}\b")
TAG_RE = re.compile(r"<[^>]+>")
ROW_RE = re.compile(r'<tr class="data-row">(.*?)</tr>', re.S)
TITLE_RE = re.compile(r'<a href="(/job/[^"]+)"[^>]*class="jobTitle-link"[^>]*>(.*?)</a>', re.S)
LOC_RE = re.compile(r'<span class="jobLocation">\s*(.*?)\s*</span>', re.S)
DATE_RE = re.compile(r'<span class="jobDate">\s*(.*?)\s*</span>', re.S)
TOTAL_RE = re.compile(r"of <b>\s*(\d+)\s*</b>")


def _strip_html(raw: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.I)
    text = TAG_RE.sub(" ", text)
    return html.unescape(re.sub(r"[ \t]+", " ", text).strip())


def _origin(tenant: str) -> str:
    """tenant is a host (careers.wipro.com / acme.jobs.hr.cloud.sap)."""
    host = tenant.strip()
    if "://" in host:
        host = urlparse(host).netloc
    return f"https://{host}"


def _discover_locales(session, origin: str) -> list[str]:
    """Best-effort: scrape the /search/ page for advertised locale codes."""
    try:
        resp = session.get(f"{origin}/search/", timeout=20)
        locales = list(dict.fromkeys(LOCALE_RE.findall(resp.text)))
        if locales:
            return locales[:MAX_LOCALES]
    except Exception:
        pass
    return ["en_US"]


def _parse_start(raw: str) -> str:
    """'2/27/26' or '27.02.2026' -> ISO date, best-effort."""
    raw = (raw or "").strip()
    for fmt in ("%m/%d/%y", "%m/%d/%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            from datetime import datetime
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _iter_jobs(session, origin: str, locale: str):
    """Yield job dicts from the CSB/RMK paged JSON endpoint."""
    seen: set[str] = set()
    for page in range(MAX_PAGES):
        try:
            resp = session.post(
                f"{origin}/services/recruiting/v1/jobs",
                json={"locale": locale, "pageNumber": page},
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception:
            return
        items = data.get("jobSearchResult") or []
        if not items:
            return
        for item in items:
            j = item.get("response") or {}
            jid = str(j.get("id") or "")
            if jid and jid in seen:
                continue
            if jid:
                seen.add(jid)
            yield j
        if len(items) < 10:
            return
        time.sleep(0.3)


def _job_url(origin: str, j: dict, locale: str) -> str:
    slug = j.get("unifiedUrlTitle") or j.get("urlTitle") or ""
    jid = j.get("id") or ""
    if slug and jid:
        return f"{origin}/job/{slug}/{jid}-{locale}"
    return ""


def _location_of(j: dict) -> str:
    locs = j.get("jobLocationShort") or []
    cleaned = [re.sub(r"<[^>]+>|<br\s*/?>", " ", str(l)).strip(" ,") for l in locs]
    cleaned = [c for c in cleaned if c]
    if cleaned:
        return "; ".join(cleaned[:3])
    parts = [p for p in [j.get("jobLocationState"), j.get("jobLocationCountry")] if p]
    return ", ".join(str(x[0]) for x in parts if x) if parts else ""


def _iter_jobs_rmk(session, origin: str):
    """Yield normalized job dicts from the legacy RMK HTML /search/ pages.

    Used when the CSB JSON endpoint is absent/unauthorized (custom RMK
    domains like careers.capgemini.com). Paginates via ?startrow=N.
    """
    total_pages = MAX_HTML_PAGES
    first_resp = None
    try:
        first_resp = session.get(f"{origin}/search/", timeout=30)
        first_resp.raise_for_status()
        m = TOTAL_RE.search(first_resp.text)
        if m:
            total_pages = min(MAX_HTML_PAGES, -(-int(m.group(1)) // 25))
    except Exception:
        return

    for page in range(total_pages):
        if page == 0:
            resp = first_resp
        else:
            try:
                resp = session.get(f"{origin}/search/?startrow={page * 25}", timeout=30)
                resp.raise_for_status()
            except Exception:
                return
        found = False
        for block in ROW_RE.findall(resp.text):
            tm = TITLE_RE.search(block)
            if not tm:
                continue
            found = True
            href, title_html = tm.group(1), tm.group(2)
            loc_m = LOC_RE.search(block)
            date_m = DATE_RE.search(block)
            jid = href.rstrip("/").rsplit("/", 1)[-1]
            yield {
                "id": jid,
                "title": _strip_html(title_html),
                "location": _strip_html(loc_m.group(1)) if loc_m else "",
                "url": f"{origin}{href}",
                "posted_at": _parse_rmk_date(date_m.group(1)) if date_m else "",
            }
        if not found:
            return
        time.sleep(0.3)


def _parse_rmk_date(raw: str) -> str:
    """'Dec 9, 2026' -> ISO date."""
    from datetime import datetime
    try:
        return datetime.strptime((raw or "").strip(), "%b %d, %Y").date().isoformat()
    except ValueError:
        return ""


def _fetch_description(session, url: str) -> str:
    if not url:
        return ""
    try:
        resp = session.get(url, timeout=20)
        m = re.search(r'itemprop="description"[^>]*>(.*?)</(?:div|section)>', resp.text, re.S | re.I)
        chunk = m.group(1) if m else resp.text
        return _strip_html(chunk)[:8000]
    except Exception:
        return ""


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """SAP SuccessFactors career site (CSB/RMK JSON endpoint).

    ``tenant`` is the career-site host — e.g. ``careers.wipro.com`` or
    ``acme.jobs.hr.cloud.sap``. Works for custom RMK domains and
    *.jobs.hr.cloud.sap / *.successfactors.* hosts that expose
    POST /services/recruiting/v1/jobs.
    """
    session = build_session()
    origin = _origin(tenant)
    locales = _discover_locales(session, origin)
    terms = [t for t in (terms_lower or []) if t]

    jobs: dict[str, dict] = {}
    locale_of: dict[str, str] = {}
    for locale in locales:
        for j in _iter_jobs(session, origin, locale):
            jid = str(j.get("id") or "")
            if jid and jid not in jobs:
                jobs[jid] = j
                locale_of[jid] = locale
        if len(jobs) >= 500:
            break

    if not jobs:
        # Legacy RMK career site — CSB endpoint absent/unauthorized,
        # parse the server-rendered /search/ HTML instead.
        rows = []
        detail_fetches = 0
        for j in _iter_jobs_rmk(session, origin):
            title = j["title"]
            blob = f"{title} {j['location']}".lower()
            matched = not terms or any(t in blob for t in terms)
            description = ""
            if matched and detail_fetches < MAX_DETAIL_FETCHES:
                detail_fetches += 1
                description = _fetch_description(session, j["url"])
            rows.append(
                {
                    "external_id": j["id"] or j["url"],
                    "title": title,
                    "location": j["location"],
                    "url": j["url"],
                    "apply_url": j["url"],
                    "description": description,
                    "posted_at": j["posted_at"],
                    "employment_type": "",
                    "is_remote": None,
                    "department": "",
                }
            )
        return rows

    rows = []
    detail_fetches = 0
    for jid, j in jobs.items():
        locale = locale_of.get(jid, locales[0])
        url = _job_url(origin, j, locale)
        title = str(j.get("unifiedStandardTitle") or j.get("title") or "")
        blob = f"{title} {_location_of(j)}".lower()
        matched = not terms or any(t in blob for t in terms)
        description = ""
        if matched and detail_fetches < MAX_DETAIL_FETCHES:
            detail_fetches += 1
            description = _fetch_description(session, url)
        rows.append(
            {
                "external_id": jid or url,
                "title": title,
                "location": _location_of(j),
                "url": url,
                "apply_url": url,
                "description": description,
                "posted_at": _parse_start(str(j.get("unifiedStandardStart") or "")),
                "employment_type": "",
                "is_remote": None,
                "department": ", ".join(j.get("custRMKMappingPicklist") or []) or "",
            }
        )
    return rows
