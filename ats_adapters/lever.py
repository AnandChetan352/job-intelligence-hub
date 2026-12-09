from __future__ import annotations

from datetime import datetime, timezone

from ats_adapters.common import build_session, get_json

API = "https://api.lever.co/v0/postings/{tenant}"


def _ms_to_iso(ms: object) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return ""


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """Lever Postings API — returns all postings as JSON."""
    session = build_session()
    data = get_json(session, API.format(tenant=tenant), params={"mode": "json"})
    rows = []
    for j in data if isinstance(data, list) else []:
        cats = j.get("categories") or {}
        workplace = j.get("workplaceType") or ""
        rows.append(
            {
                "external_id": str(j.get("id", "")),
                "title": j.get("text", ""),
                "location": cats.get("location", "") or "",
                "url": j.get("hostedUrl", ""),
                "apply_url": j.get("applyUrl", "") or j.get("hostedUrl", ""),
                "description": j.get("descriptionPlain") or j.get("description", ""),
                "posted_at": _ms_to_iso(j.get("createdAt")),
                "employment_type": cats.get("commitment", "") or "",
                "is_remote": workplace.lower() == "remote" if workplace else None,
                "department": cats.get("team", "") or cats.get("department", "") or "",
            }
        )
    return rows
