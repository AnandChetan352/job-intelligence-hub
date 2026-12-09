from __future__ import annotations

from ats_adapters.common import build_session, get_json

API = "https://api.ashbyhq.com/posting-api/job-board/{tenant}"


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """Ashby Job Board Posting API — returns all listed postings."""
    session = build_session()
    data = get_json(session, API.format(tenant=tenant))
    rows = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        rows.append(
            {
                "external_id": str(j.get("id", "")),
                "title": j.get("title", ""),
                "location": j.get("location", "") or "",
                "url": j.get("jobUrl", ""),
                "apply_url": j.get("applyUrl", "") or j.get("jobUrl", ""),
                "description": j.get("descriptionHtml") or j.get("descriptionPlain") or j.get("description", ""),
                "posted_at": str(j.get("publishedAt", ""))[:10],
                "employment_type": j.get("employmentType", "") or "",
                "is_remote": None,
                "department": j.get("department", "") or "",
            }
        )
    return rows
