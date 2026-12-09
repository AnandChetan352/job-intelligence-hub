"""Headless daily scrape — runs the same pipeline as the Streamlit app.

Designed for GitHub Actions cron (HF Spaces sleeps when idle). Rotates
through SEARCH_TERMS groups so each run stays within a reasonable runtime.

Env:
    DATABASE_URL  - Postgres/Supabase URL (falls back to local SQLite)

Usage:
    python scripts/daily_scrape.py
"""
from __future__ import annotations

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from connectors import ALL_CONNECTORS, fetch_all_sources  # noqa: E402
from enricher import enrich_and_deduplicate  # noqa: E402
from fx import fetch_fx_to_inr  # noqa: E402
from storage import sync_jobs_with_db  # noqa: E402

# Rotated daily: day-of-year % 3 picks one group (~4 terms per run).
SEARCH_TERM_GROUPS = [
    [".NET MAUI", "React Native", "Data Scientist", "Backend Engineer"],
    ["DevOps", "Product Manager", "QA Engineer", "Flutter"],
    ["Python Developer", "Java Developer", "ML Engineer", "Full Stack"],
]

RESULTS_PER_QUERY = 10
OWNER_ID = "system-cron"
# Cap company-careers fetches per run; the slice rotates daily so every
# discovered company is covered over time without blowing the job timeout.
MAX_COMPANY_CAREERS = int(os.environ.get("MAX_COMPANY_CAREERS", "400"))


def _debug_snapshot(label: str) -> None:
    """Print registry coverage + ATS breakdown for Actions log debugging."""
    try:
        from collections import Counter
        from company_connectors import ensure_seeded
        from registry import store as registry_store
        ensure_seeded()  # no-op if already seeded; makes snapshot meaningful on fresh DBs
        companies = registry_store.list_companies()
        by_status = Counter(c.get("detection_status") or "unknown" for c in companies)
        by_ats = Counter(
            c.get("ats") or "none"
            for c in companies
            if (c.get("detection_status") or "") == "detected"
        )
        print(
            f"[debug] {label}: {len(companies)} companies | "
            f"status={dict(by_status)} | detected_by_ats={dict(by_ats)}",
            flush=True,
        )
    except Exception as exc:
        print(f"[debug] {label}: coverage snapshot failed: {exc}", flush=True)


def _debug_term_stats() -> None:
    """Print top terms by rows-per-run if the term_stats table exists."""
    try:
        from sqlalchemy import text
        from storage import get_engine
        with get_engine().connect() as conn:
            rows = conn.execute(text(
                "SELECT term, runs, CAST(rows AS REAL) / NULLIF(runs, 0) AS y "
                "FROM term_stats ORDER BY y DESC LIMIT 10"
            )).fetchall()
        print("[debug] top terms by yield:", flush=True)
        for term, runs, y in rows:
            print(f"  {term:<30} runs={runs:<4} yield={y:.1f}", flush=True)
    except Exception:
        pass  # table may not exist yet — non-fatal


def main() -> int:
    group = SEARCH_TERM_GROUPS[date.today().timetuple().tm_yday % len(SEARCH_TERM_GROUPS)]
    print(f"Search terms today: {group}", flush=True)
    print(f"[debug] DATABASE_URL set: {bool(os.environ.get('DATABASE_URL'))}", flush=True)
    _debug_snapshot("before scrape")

    try:
        fx = fetch_fx_to_inr()
    except Exception as exc:
        print(f"FX fetch failed, using fallback: {exc}", flush=True)
        from fx import FXSnapshot
        fx = FXSnapshot(provider="static-fallback", rates_to_inr={}, updated_utc="")

    raw_rows, health = fetch_all_sources(
        search_terms=group,
        selected_sources=list(ALL_CONNECTORS),
        location="India",
        country_indeed="India",
        remote_only=False,
        results_per_query=RESULTS_PER_QUERY,
        hours_old=None,
        fetch_descriptions=False,
        proxies=[],
        include_company_careers=True,
        max_company_careers=MAX_COMPANY_CAREERS,
    )

    print("\nConnector health:")
    for h in health:
        print(f"  {h.source:<28} {h.status:<7} rows={h.count:<4} {h.latency_sec}s  {h.message[:80]}")

    if not raw_rows:
        print("No jobs returned — nothing to sync.")
        return 0

    careers_rows = [r for r in raw_rows if str(r.get("source", "")).startswith("careers:")]
    print(f"[debug] raw_rows={len(raw_rows)} (careers={len(careers_rows)})", flush=True)

    df_enriched = enrich_and_deduplicate(
        raw_jobs=raw_rows,
        fx=fx,
        target_monthly_inr=100_000.0,  # ~12 LPA target for salary_status bucketing
        user_terms=group,
    )
    df_synced = sync_jobs_with_db(df_enriched, owner_id=OWNER_ID)
    print(f"\nSynced {len(df_synced)} jobs to database (owner={OWNER_ID}).")
    _debug_snapshot("after scrape")
    _debug_term_stats()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
