from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import text

from storage import get_engine


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def init_registry_db(engine=None) -> None:
    """Create the companies table in the shared app database (SQLite or Postgres)."""
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(text(
            """
            CREATE TABLE IF NOT EXISTS companies (
                domain TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                country TEXT,
                career_url TEXT,
                ats TEXT,
                ats_tenant TEXT,
                detection_status TEXT DEFAULT 'unknown',
                last_checked_utc TEXT,
                notes TEXT DEFAULT ''
            )
            """
        ))


def seed_companies(companies: list[dict], engine=None) -> int:
    """Insert seed companies, skipping domains that already exist."""
    engine = engine or get_engine()
    init_registry_db(engine)
    inserted = 0
    with engine.begin() as conn:
        for c in companies:
            res = conn.execute(text(
                """
                INSERT INTO companies (name, domain, country)
                VALUES (:name, :domain, :country)
                ON CONFLICT (domain) DO NOTHING
                """
            ), {"name": c["name"], "domain": c["domain"], "country": c.get("country", "")})
            inserted += res.rowcount or 0
    return inserted


def list_companies(ats: str | None = None, detection_status: str | None = None, engine=None) -> list[dict]:
    engine = engine or get_engine()
    init_registry_db(engine)
    query = "SELECT * FROM companies WHERE 1=1"
    params: dict = {}
    if ats:
        query += " AND ats = :ats"
        params["ats"] = ats
    if detection_status:
        query += " AND detection_status = :ds"
        params["ds"] = detection_status
    query += " ORDER BY name"
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(query), params).mappings().all()]


def get_company(domain: str, engine=None) -> dict | None:
    engine = engine or get_engine()
    init_registry_db(engine)
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM companies WHERE domain = :d"), {"d": domain}
        ).mappings().first()
        return dict(row) if row else None


def update_detection(
    domain: str,
    ats: str | None,
    ats_tenant: str | None,
    career_url: str | None,
    status: str,
    engine=None,
) -> None:
    engine = engine or get_engine()
    init_registry_db(engine)
    with engine.begin() as conn:
        conn.execute(text(
            """
            UPDATE companies
            SET ats = :ats, ats_tenant = :tenant, career_url = :url,
                detection_status = :status, last_checked_utc = :now
            WHERE domain = :domain
            """
        ), {
            "ats": ats, "tenant": ats_tenant, "url": career_url,
            "status": status, "now": _now_utc(), "domain": domain,
        })


def coverage_stats(engine=None) -> dict[str, int]:
    engine = engine or get_engine()
    init_registry_db(engine)
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT detection_status, COUNT(*) AS n FROM companies GROUP BY detection_status"
        )).all()
    return {r[0]: r[1] for r in rows}
