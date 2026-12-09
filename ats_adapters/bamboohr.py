from __future__ import annotations

from ats_adapters.common import build_session, get_json

LIST_API = "https://{tenant}.bamboohr.com/careers/list"
DETAIL_API = "https://{tenant}.bamboohr.com/careers/{job_id}/detail"
MAX_DETAIL_FETCHES = 30


def _location_of(job: dict) -> str:
    loc = job.get("location") or job.get("atsLocation") or {}
    if isinstance(loc, dict):
        return ", ".join(p for p in [loc.get("city", ""), loc.get("state", ""), loc.get("country", "")] if p)
    return str(loc or "")


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """BambooHR careers list + per-job detail for term-matched postings.

    The list endpoint has no description/date — details are fetched only for
    postings whose title/location matches the search terms (capped).
    """
    session = build_session()
    data = get_json(session, LIST_API.format(tenant=tenant))
    listings = data.get("result") or []

    def _matches(job: dict) -> bool:
        if not terms_lower:
            return True
        blob = f"{job.get('jobOpeningName', '')} {_location_of(job)}".lower()
        return any(t in blob for t in terms_lower if t)

    matched = [j for j in listings if _matches(j)][:MAX_DETAIL_FETCHES]
    rows = []
    for job in matched:
        detail = {}
        try:
            detail = (get_json(session, DETAIL_API.format(tenant=tenant, job_id=job.get("id"))) or {}).get("result", {}).get("jobOpening", {})
        except Exception:
            pass
        jd = detail.get("jobOpening") or detail
        rows.append(
            {
                "external_id": str(job.get("id", "")),
                "title": job.get("jobOpeningName", ""),
                "location": _location_of(job),
                "url": jd.get("url", "") or f"https://{tenant}.bamboohr.com/careers/{job.get('id')}",
                "apply_url": jd.get("url", "") or f"https://{tenant}.bamboohr.com/careers/{job.get('id')}",
                "description": jd.get("description", ""),
                "posted_at": str(jd.get("datePosted", ""))[:10],
                "employment_type": job.get("employmentStatusLabel", "") or "",
                "is_remote": bool(job.get("isRemote")) if job.get("isRemote") is not None else None,
                "department": job.get("departmentLabel", "") or "",
                "salary_text": jd.get("compensation", "") or "",
            }
        )
    return rows
