from __future__ import annotations

from ats_adapters.common import build_session, get_json

API = "https://apply.workable.com/api/v1/widget/accounts/{tenant}"


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """Workable widget API — one request returns the full board with descriptions."""
    session = build_session()
    data = get_json(session, API.format(tenant=tenant), params={"details": "true"})
    rows = []
    for j in data.get("jobs", []):
        locs = [
            ", ".join(p for p in [l.get("city", ""), l.get("region", ""), l.get("country", "")] if p)
            for l in (j.get("locations") or [])
            if not l.get("hidden")
        ]
        locs = [l for l in locs if l]
        dept = j.get("department") or (j.get("source") or {}).get("display_name", "")
        rows.append(
            {
                "external_id": str(j.get("shortcode", "")),
                "title": j.get("title", ""),
                "location": "; ".join(locs),
                "url": j.get("url", ""),
                "apply_url": j.get("application_url", "") or j.get("url", ""),
                "description": j.get("description", ""),
                "posted_at": str(j.get("published_on", ""))[:10],
                "employment_type": j.get("employment_type", "") or "",
                "is_remote": bool(j.get("telecommuting")) if j.get("telecommuting") is not None else None,
                "department": dept,
            }
        )
    return rows
