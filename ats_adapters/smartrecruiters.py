from __future__ import annotations

import re

from ats_adapters.common import build_session, get_json

API = "https://api.smartrecruiters.com/v1/companies/{tenant}/postings"
WEB = "https://jobs.smartrecruiters.com/{tenant}/{ref}-{slug}"
PAGE_SIZE = 100
MAX_PAGES = 5


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """SmartRecruiters Postings API — paginated list of all postings."""
    session = build_session()
    rows = []
    offset = 0
    for _ in range(MAX_PAGES):
        data = get_json(
            session,
            API.format(tenant=tenant),
            params={"limit": PAGE_SIZE, "offset": offset},
        )
        content = data.get("content", [])
        if not content:
            break
        for j in content:
            loc = j.get("location") or {}
            loc_text = ", ".join(
                p for p in [loc.get("city", ""), loc.get("country", "")] if p
            ) or ("Remote" if loc.get("remote") else "")
            name = j.get("name", "")
            ref = j.get("ref") or j.get("id", "")
            web_url = WEB.format(tenant=tenant, ref=ref, slug=_slug(name))
            rows.append(
                {
                    "external_id": str(j.get("id", "")),
                    "title": name,
                    "location": loc_text,
                    "url": web_url,
                    "apply_url": web_url,
                    "description": "",
                    "posted_at": str(j.get("releasedDate", ""))[:10],
                    "employment_type": "",
                    "is_remote": bool(loc.get("remote")) if loc.get("remote") is not None else None,
                    "department": "",
                }
            )
        total = data.get("totalFound", 0)
        offset += len(content)
        if offset >= total or len(content) < PAGE_SIZE:
            break
    return rows
