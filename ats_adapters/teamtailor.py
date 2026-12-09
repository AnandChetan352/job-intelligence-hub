from __future__ import annotations

from ats_adapters.common import build_session, get_json

API = "https://{tenant}.teamtailor.com/jobs.json"
MAX_PAGES = 5

_EMP_TYPE_MAP = {
    "FULL_TIME": "Full-time",
    "PART_TIME": "Part-time",
    "INTERN": "Internship",
    "TEMPORARY": "Contract / Freelance",
    "VOLUNTEER": "Volunteer",
    "CONTRACT": "Contract / Freelance",
}


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """Teamtailor public JSON Feed (jobs.json) with next_url pagination."""
    session = build_session()
    rows = []
    url = API.format(tenant=tenant)
    for _ in range(MAX_PAGES):
        data = get_json(session, url) if url.startswith("http") else get_json(session, url)
        for item in data.get("items", []):
            jp = item.get("_jobposting") or {}
            locs = []
            for place in jp.get("jobLocation") or []:
                addr = place.get("address") or {}
                loc = ", ".join(p for p in [addr.get("addressLocality", ""), addr.get("addressCountry", "")] if p)
                if loc:
                    locs.append(loc)
            emp = str(jp.get("employmentType", "")).upper()
            rows.append(
                {
                    "external_id": str(jp.get("identifier", {}).get("value") or item.get("id", "")),
                    "title": item.get("title", ""),
                    "location": "; ".join(locs),
                    "url": item.get("url", ""),
                    "apply_url": item.get("url", ""),
                    "description": item.get("content_html", ""),
                    "posted_at": str(item.get("date_published") or jp.get("datePosted", ""))[:10],
                    "employment_type": _EMP_TYPE_MAP.get(emp, emp.title() if emp else ""),
                    "is_remote": None,
                    "department": "",
                }
            )
        next_url = data.get("next_url")
        if not next_url:
            break
        url = next_url
    return rows
