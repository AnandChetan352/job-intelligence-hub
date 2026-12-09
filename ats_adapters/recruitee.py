from __future__ import annotations

from ats_adapters.common import build_session, get_json

API = "https://{tenant}.recruitee.com/api/offers/"


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """Recruitee public offers API — full board in one request, incl. salary."""
    session = build_session()
    data = get_json(session, API.format(tenant=tenant))
    rows = []
    for j in data.get("offers", []):
        locs = [
            ", ".join(p for p in [l.get("city", ""), l.get("country", "")] if p)
            for l in (j.get("locations") or [])
        ]
        locs = [l for l in locs if l]
        sal = j.get("salary") or {}
        desc = "\n".join(p for p in [j.get("description", ""), j.get("requirements", "")] if p)
        remote = j.get("remote")
        rows.append(
            {
                "external_id": str(j.get("guid") or j.get("id", "")),
                "title": j.get("title", ""),
                "location": "; ".join(locs) or j.get("city", ""),
                "url": j.get("careers_url", ""),
                "apply_url": j.get("careers_url", ""),
                "description": desc,
                "posted_at": str(j.get("published_at", ""))[:10],
                "employment_type": str(j.get("employment_type_code", "")).replace("_", "-").title(),
                "is_remote": bool(remote) if remote is not None else None,
                "department": j.get("department", "") or "",
                "min_salary": sal.get("min"),
                "max_salary": sal.get("max"),
                "currency": sal.get("currency"),
                "interval": sal.get("period"),
            }
        )
    return rows
