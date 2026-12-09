from __future__ import annotations

import re
import time

from ats_adapters.common import build_session

MAX_PAGES = 50          # 10 jobs/page -> up to ~500 postings per locale
MAX_DETAIL_FETCHES = 20
LOCALE_PATTERN = re.compile(r"[a-z]{2}_[A-Z]{2}")


def _split_tenant(tenant: str) -> tuple[str, str]:
    """Accept 'host/site' or bare 'host'; return (host, site_or_empty)."""
    tenant = tenant.strip()
    if "/" in tenant:
        host, site = tenant.split("/", 1)
        site = site.strip("/").split("/")[0]
        # strip leading locale segment like en-US
        if re.fullmatch(r"[a-z]{2}(-[A-Z]{2})?", site):
            parts = tenant.split("/")
            site = parts[2].strip("/") if len(parts) > 2 else ""
        return host, site
    return tenant, ""


def _discover_site(session, host: str) -> str:
    """Fetch the tenant root page and extract the first site path segment."""
    try:
        resp = session.get(f"https://{host}/", timeout=20)
        for m in re.finditer(r'href="(/[A-Za-z0-9_-]+/?)"', resp.text):
            seg = m.group(1).strip("/").split("/")[0]
            if seg and not LOCALE_PATTERN.match(seg) and seg.lower() not in ("wday", "jobs", "en"):
                return seg
    except Exception:
        pass
    return ""


def _parse_posted_on(text: str):
    """'Posted Today' / 'Posted 3 Days Ago' -> ISO date or ''."""
    from datetime import datetime, timedelta, timezone
    t = (text or "").lower()
    today = datetime.now(timezone.utc).date()
    if "today" in t:
        return today.isoformat()
    if "yesterday" in t:
        return (today - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\s+days?\s+ago", t)
    if m:
        return (today - timedelta(days=int(m.group(1)))).isoformat()
    m = re.search(r"(\d+)\s+weeks?\s+ago", t)
    if m:
        return (today - timedelta(weeks=int(m.group(1)))).isoformat()
    return ""


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """Workday CXS JSON API — POST /wday/cxs/{tenant}/{site}/jobs.

    ``tenant`` is 'host/site' (e.g. nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite)
    as captured by the detector; a bare host triggers site auto-discovery.
    """
    session = build_session()
    host, site = _split_tenant(tenant)
    slug = host.split(".")[0]
    if not site:
        site = _discover_site(session, host)
    if not site:
        raise RuntimeError(f"Workday site not found for {host}")

    base = f"https://{host}/wday/cxs/{slug}/{site}"
    postings: list[dict] = []
    offset = 0
    for _ in range(MAX_PAGES):
        data = None
        for attempt in range(3):
            try:
                resp = session.post(
                    f"{base}/jobs",
                    json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": ""},
                    timeout=30,
                )
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as exc:
                # Workday throttles aggressively (429) — back off and retry
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status == 429 and attempt < 2:
                    time.sleep(15 * (attempt + 1))
                    continue
                raise
        if data is None:
            break
        batch = data.get("jobPostings") or []
        postings.extend(batch)
        total = data.get("total") or 0
        offset += len(batch)
        if not batch or offset >= total or offset >= 300:
            break
        time.sleep(0.3)

    terms = [t for t in (terms_lower or []) if t]

    def _matched(p: dict) -> bool:
        if not terms:
            return True
        blob = f"{p.get('title', '')} {p.get('locationsText', '')} {p.get('bulletFields', '')}".lower()
        return any(t in blob for t in terms)

    rows = []
    detail_fetches = 0
    for p in postings:
        external = p.get("externalPath", "")
        matched = _matched(p)
        description = ""
        if matched and detail_fetches < MAX_DETAIL_FETCHES:
            detail_fetches += 1
            try:
                d = session.get(f"{base}{external}", timeout=20).json()
                info = (d.get("jobPostingInfo") or {})
                description = info.get("jobDescription", "") or ""
                posted = info.get("startDate") or ""
            except Exception:
                posted = ""
            time.sleep(0.4)  # Workday throttles detail calls hard (429s)
        else:
            posted = ""
        rows.append(
            {
                "external_id": external.rsplit("/", 1)[-1] or external,
                "title": p.get("title", ""),
                "location": p.get("locationsText", "") or "",
                "url": f"https://{host}/{site}{external}",
                "apply_url": f"https://{host}/{site}{external}",
                "description": description,
                "posted_at": posted or _parse_posted_on(p.get("postedOn", "")),
                "employment_type": "",
                "is_remote": None,
                "department": "",
            }
        )
    return rows
