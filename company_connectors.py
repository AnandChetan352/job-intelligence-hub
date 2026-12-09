from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import time
from typing import Any

from ats_adapters import ADAPTERS
from connectors import ConnectorHealth
from registry import detector, seed, store

MAX_WORKERS = 6


def ensure_seeded(engine=None) -> None:
    store.seed_companies(seed.SEED_COMPANIES, engine=engine)


def _matches_terms(posting: dict, terms_lower: list[str]) -> str | None:
    """Return the first search term found in the posting, else None."""
    blob = " ".join(
        str(posting.get(k) or "")
        for k in ("title", "description", "location", "department")
    ).lower()
    for term in terms_lower:
        if term and term in blob:
            return term
    return None


def _posted_within(posting: dict, hours_old: int | None) -> bool:
    if not hours_old:
        return True
    raw = str(posting.get("posted_at") or "")[:10]
    try:
        posted = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except Exception:
        return True  # unparseable dates are kept
    return posted >= datetime.now(timezone.utc) - timedelta(hours=hours_old)


def _to_common_row(posting: dict, company: dict, term: str) -> dict[str, Any]:
    domain = company["domain"]
    return {
        "source": f"careers:{company.get('ats') or 'unknown'}",
        "search_query": term,
        "title": posting.get("title", ""),
        "company": company.get("name") or domain,
        "company_url": company.get("career_url") or f"https://{domain}",
        "company_logo": "",
        "company_industry": "",
        "company_rating": None,
        "location": posting.get("location", ""),
        "is_remote": posting.get("is_remote"),
        "job_type": posting.get("employment_type", ""),
        "seniority": posting.get("seniority", ""),
        "experience": posting.get("experience", ""),
        "min_salary": posting.get("min_salary"),
        "max_salary": posting.get("max_salary"),
        "currency": posting.get("currency"),
        "interval": posting.get("interval"),
        "salary_text": posting.get("salary_text", ""),
        "date_posted": str(posting.get("posted_at") or "")[:10],
        "expiry_date": "",
        "job_url": posting.get("url", ""),
        "apply_url": posting.get("apply_url") or posting.get("url", ""),
        "description": posting.get("description", ""),
        "tags": [posting["department"]] if posting.get("department") else [],
        "timezone_info": "",
        "visa_sponsorship": False,
    }


# Tenant formats changed for host-based ATSs — cached slug-only tenants from
# older detections can't drive the new adapters, so force a re-probe.
_STALE_TENANT_HINTS = {
    "workday": "myworkdayjobs.com",
    "icims": "icims.com",
    "successfactors": ".",
}


def _tenant_is_stale(ats: str | None, tenant: str | None) -> bool:
    if not ats or not tenant:
        return False
    # internal-*.icims.com hosts are login portals, not public job boards
    if ats == "icims" and tenant.startswith("internal-"):
        return True
    # *.successfactors.* infra hosts (performancemanager5, career5, ...) are
    # asset/portal links, not the careers tenant — force re-probe so the
    # detector can resolve the real RMK/CSB host (custom domain or
    # *.jobs.hr.cloud.sap).
    if ats == "successfactors" and ".successfactors." in tenant:
        return True
    hint = _STALE_TENANT_HINTS.get(ats)
    return bool(hint) and hint not in tenant


def _resolve_detection(company: dict) -> dict:
    """Return detection info, using the DB cache or running the detector."""
    if (
        company.get("ats") and company.get("ats_tenant")
        and not _tenant_is_stale(company.get("ats"), company.get("ats_tenant"))
    ):
        return {
            "ats": company["ats"],
            "tenant": company["ats_tenant"],
            "career_url": company.get("career_url"),
            "status": company.get("detection_status") or "detected",
        }
    detected = detector.detect_company(company["domain"])
    store.update_detection(
        company["domain"],
        ats=detected["ats"],
        ats_tenant=detected["tenant"],
        career_url=detected["career_url"],
        status=detected["status"],
    )
    return detected


def _fetch_one_company(
    company: dict,
    terms_lower: list[str],
    results_per_query: int,
    hours_old: int | None,
) -> tuple[list[dict[str, Any]], ConnectorHealth]:
    t0 = time.perf_counter()
    label = f"careers:{company['domain']}"
    try:
        det = _resolve_detection(company)
        ats = det.get("ats")
        tenant = det.get("tenant")
        if not ats or ats not in ADAPTERS or not tenant:
            status = "WARNING" if det.get("status") == "unsupported" else "OK"
            return [], ConnectorHealth(
                label, status, 0, round(time.perf_counter() - t0, 2),
                f"{det.get('status', 'unknown')}: {ats or 'no ATS'}",
            )

        postings = ADAPTERS[ats].fetch_jobs(tenant, terms_lower)
        rows = []
        for p in postings:
            term = _matches_terms(p, terms_lower)
            if term is None:
                continue
            if not _posted_within(p, hours_old):
                continue
            rows.append(_to_common_row(p, company, term))
            if len(rows) >= results_per_query:
                break
        return rows, ConnectorHealth(
            label, "OK", len(rows), round(time.perf_counter() - t0, 2),
            f"{ats}:{tenant} — {len(postings)} postings scanned",
        )
    except Exception as exc:
        return [], ConnectorHealth(label, "ERROR", 0, round(time.perf_counter() - t0, 2), str(exc))


def _daily_slice(items: list, max_items: int | None, day: int | None = None) -> list:
    """Deterministically rotate ``items`` so each day covers a different slice.

    Sorts by domain, then offsets by ``day * max_items`` — over
    ``ceil(n / max_items)`` days every company is fetched exactly once.
    """
    if not max_items or len(items) <= max_items:
        return items
    from datetime import date
    day = date.today().timetuple().tm_yday if day is None else day
    ordered = sorted(items, key=lambda c: c.get("domain", ""))
    n = len(ordered)
    start = (day * max_items) % n
    return (ordered + ordered)[start:start + max_items]


def fetch_company_careers(
    search_terms: list[str],
    results_per_query: int,
    hours_old: int | None = None,
    max_companies: int | None = None,
) -> tuple[list[dict[str, Any]], list[ConnectorHealth]]:
    """Fetch matching jobs from all registered company career pages."""
    ensure_seeded()
    all_companies = store.list_companies()
    companies = _daily_slice(all_companies, max_companies)
    terms_lower = [t.strip().lower() for t in search_terms if t.strip()]

    all_rows: list[dict[str, Any]] = []
    health: list[ConnectorHealth] = []
    failed = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {
            pool.submit(_fetch_one_company, c, terms_lower, results_per_query, hours_old): c
            for c in companies
        }
        for fut in as_completed(futures):
            rows, h = fut.result()
            all_rows.extend(rows)
            health.append(h)
            if h.status == "ERROR":
                failed += 1

    stats = store.coverage_stats()
    scope = f"{len(companies)}/{len(all_companies)}" if len(companies) != len(all_companies) else str(len(companies))
    health.append(ConnectorHealth(
        "company-careers", "OK", len(all_rows), 0.0,
        f"{scope} companies | {stats.get('detected', 0)} adapter-ready | "
        f"{stats.get('unsupported', 0)} unsupported ATS | {failed} fetch errors",
    ))
    return all_rows, health


def redetect_companies(limit: int = 100) -> dict:
    """Re-probe companies whose detection is stale (no_careers/unsupported).

    Runs detector.detect_company for up to ``limit`` companies and updates
    the companies table. Returns a small summary dict for the UI.
    """
    companies = [
        c for c in store.list_companies()
        if c.get("detection_status") in ("no_careers", "unsupported", "unknown")
        and not (c.get("ats") and c.get("ats_tenant"))
    ][:limit]
    before = store.coverage_stats()

    def _probe(c):
        try:
            det = detector.detect_company(c["domain"])
            store.update_detection(
                c["domain"], ats=det["ats"], ats_tenant=det["tenant"],
                career_url=det["career_url"], status=det["status"],
            )
            return det["status"]
        except Exception:
            return "error"

    statuses: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for status in pool.map(_probe, companies):
            statuses[status] = statuses.get(status, 0) + 1

    return {
        "probed": len(companies),
        "results": statuses,
        "before": before,
        "after": store.coverage_stats(),
    }
