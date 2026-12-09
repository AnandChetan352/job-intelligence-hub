from __future__ import annotations

from ats_adapters.common import build_session, get_json

API = "https://boards-api.greenhouse.io/v1/boards/{tenant}/jobs"


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """Greenhouse Job Board API — returns all postings with full content."""
    session = build_session()
    data = get_json(session, API.format(tenant=tenant), params={"content": "true"})
    rows = []
    for j in data.get("jobs", []):
        loc = j.get("location") or {}
        rows.append(
            {
                "external_id": str(j.get("id", "")),
                "title": j.get("title", ""),
                "location": loc.get("name", "") if isinstance(loc, dict) else str(loc),
                "url": j.get("absolute_url", ""),
                "apply_url": j.get("absolute_url", ""),
                "description": j.get("content", ""),
                "posted_at": j.get("updated_at", ""),
                "employment_type": "",
                "is_remote": None,
                "department": ", ".join(d.get("name", "") for d in j.get("departments", []) if isinstance(d, dict)),
            }
        )
    return rows
