from __future__ import annotations

import os
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

STATUS_OPTIONS = ["New", "Saved", "Applied", "Interview", "Offer", "Rejected", "Ignored"]

DB_PATH = os.environ.get("SQLITE_PATH", "jobs_history.db")

# Columns persisted for every scraped job. Kept in sync with enricher output.
JOB_COLUMNS = [
    "job_id", "title", "company", "company_logo", "company_url", "company_industry",
    "company_rating", "source", "search_query", "location", "timezone_info",
    "work_mode", "employment_type", "seniority", "experience_text", "min_exp_years",
    "max_exp_years", "notice_period", "must_have_skills", "nice_to_have_skills",
    "education", "relocation", "visa_note", "job_function", "benefits",
    "apply_deadline",
    "visa_sponsorship", "skills", "salary_status", "salary_source", "original_salary",
    "posted_currency", "fx_rate_to_inr", "min_inr_annual", "max_inr_annual",
    "est_annual_inr", "est_monthly_inr", "est_lpa", "date_posted", "expiry_date",
    "job_url", "apply_url", "description", "relevance", "also_listed_on", "sources_count",
]


def _make_engine() -> Engine:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        # Supabase supplies postgres://...; SQLAlchemy wants postgresql+psycopg://
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        # Supabase transaction pooler (pgbouncer) breaks psycopg3 prepared
        # statements -> DuplicatePreparedStatement. Disable auto-prepare.
        return create_engine(
            url,
            pool_pre_ping=True,
            pool_size=3,
            max_overflow=2,
            connect_args={"prepare_threshold": None},
        )
    return create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = _make_engine()
    return _engine


def init_db(engine: Engine | None = None) -> None:
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(text(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                title TEXT, company TEXT, company_logo TEXT, company_url TEXT,
                company_industry TEXT, company_rating REAL, source TEXT,
                search_query TEXT, location TEXT, timezone_info TEXT,
                work_mode TEXT, employment_type TEXT, seniority TEXT,
                experience_text TEXT, min_exp_years INTEGER,
                max_exp_years INTEGER, notice_period TEXT,
                must_have_skills TEXT, nice_to_have_skills TEXT,
                education TEXT, relocation TEXT, visa_note TEXT,
                job_function TEXT, benefits TEXT, apply_deadline TEXT,
                visa_sponsorship BOOLEAN,
                skills TEXT, salary_status TEXT, salary_source TEXT,
                original_salary TEXT, posted_currency TEXT, fx_rate_to_inr REAL,
                min_inr_annual REAL, max_inr_annual REAL,
                est_annual_inr REAL, est_monthly_inr REAL, est_lpa REAL,
                date_posted TEXT, expiry_date TEXT,
                job_url TEXT, apply_url TEXT, description TEXT, relevance TEXT,
                also_listed_on TEXT, sources_count INTEGER,
                first_seen_utc TEXT, last_seen_utc TEXT,
                app_status TEXT DEFAULT 'New', notes TEXT DEFAULT ''
            )
            """
        ))
        # Per-user application tracker. Job catalog rows are shared; tracker
        # state (status/notes/first-seen) is scoped by owner_id so multiple
        # users don't see each other's pipeline.
        conn.execute(text(
            """
            CREATE TABLE IF NOT EXISTS job_tracker (
                owner_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                app_status TEXT DEFAULT 'New',
                notes TEXT DEFAULT '',
                first_seen_utc TEXT,
                updated_utc TEXT,
                PRIMARY KEY (owner_id, job_id)
            )
            """
        ))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jobs_salary ON jobs(salary_status)"))
        # Lightweight migrations for columns added after the initial schema.
        new_columns = {
            "relevance": "TEXT",
            "max_exp_years": "INTEGER",
            "notice_period": "TEXT",
            "must_have_skills": "TEXT",
            "nice_to_have_skills": "TEXT",
            "education": "TEXT",
            "relocation": "TEXT",
            "visa_note": "TEXT",
            "job_function": "TEXT",
            "benefits": "TEXT",
            "apply_deadline": "TEXT",
        }
        for col, col_type in new_columns.items():
            if engine.dialect.name == "postgresql":
                conn.execute(text(f"ALTER TABLE jobs ADD COLUMN IF NOT EXISTS {col} {col_type}"))
            else:
                try:
                    conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {col} {col_type}"))
                except Exception:
                    pass  # column already exists


def _clean(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    if isinstance(v, bool):
        return v
    return v


def sync_jobs_with_db(df: pd.DataFrame, owner_id: str = "anonymous", engine: Engine | None = None) -> pd.DataFrame:
    """Upserts scraped jobs into the shared catalog and attaches per-user
    is_new / app_status / notes columns from job_tracker."""
    if df.empty:
        return df

    engine = engine or get_engine()
    init_db(engine)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    cols = [c for c in JOB_COLUMNS if c in df.columns]
    placeholders = ", ".join(f":{c}" for c in cols)
    col_list = ", ".join(cols)
    updates = ", ".join(
        f"{c} = excluded.{c}" for c in cols if c != "job_id"
    ) + ", last_seen_utc = excluded.last_seen_utc"

    upsert_sql = text(
        f"""
        INSERT INTO jobs ({col_list}, first_seen_utc, last_seen_utc)
        VALUES ({placeholders}, :first_seen_utc, :last_seen_utc)
        ON CONFLICT (job_id) DO UPDATE SET {updates}
        """
    )

    with engine.begin() as conn:
        existing = {
            r[0]: (r[1], r[2])
            for r in conn.execute(
                text("SELECT job_id, app_status, notes FROM job_tracker WHERE owner_id = :o"),
                {"o": owner_id},
            ).all()
        }

        is_new_flags, statuses, notes_list = [], [], []
        tracker_params = []
        job_params = []

        for _, row in df.iterrows():
            jid = row["job_id"]
            rec = {c: _clean(row.get(c)) for c in cols}
            rec["first_seen_utc"] = now
            rec["last_seen_utc"] = now
            job_params.append(rec)

            if jid in existing:
                is_new_flags.append(False)
                statuses.append(existing[jid][0] or "New")
                notes_list.append(existing[jid][1] or "")
            else:
                is_new_flags.append(True)
                statuses.append("New")
                notes_list.append("")
                tracker_params.append(
                    {"o": owner_id, "j": jid, "s": "New", "n": "", "f": now, "u": now}
                )

        conn.execute(upsert_sql, job_params)
        if tracker_params:
            conn.execute(text(
                """
                INSERT INTO job_tracker (owner_id, job_id, app_status, notes, first_seen_utc, updated_utc)
                VALUES (:o, :j, :s, :n, :f, :u)
                ON CONFLICT (owner_id, job_id) DO NOTHING
                """
            ), tracker_params)

    out = df.copy()
    out["is_new"] = is_new_flags
    out["app_status"] = statuses
    out["notes"] = notes_list
    return out


def attach_tracker_state(df: pd.DataFrame, owner_id: str = "anonymous", engine: Engine | None = None) -> pd.DataFrame:
    """Attach per-user app_status / notes / is_new to an already-loaded df
    (used for warm-start rows that bypass sync_jobs_with_db)."""
    if df.empty or "job_id" not in df.columns:
        return df
    engine = engine or get_engine()
    init_db(engine)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT job_id, app_status, notes FROM job_tracker WHERE owner_id = :o"),
            {"o": owner_id},
        ).all()

    wanted = set(df["job_id"].astype(str))
    tracker = {
        str(r[0]): (r[1] or "New", r[2] or "")
        for r in rows
        if str(r[0]) in wanted
    }
    out = df.copy()
    out["app_status"] = out["job_id"].astype(str).map(lambda j: tracker.get(j, ("New", ""))[0])
    out["notes"] = out["job_id"].astype(str).map(lambda j: tracker.get(j, ("New", ""))[1])
    out["is_new"] = ~out["job_id"].astype(str).isin(tracker.keys())
    return out


def update_job_status(job_id: str, app_status: str, notes: str, owner_id: str = "anonymous", engine: Engine | None = None) -> None:
    engine = engine or get_engine()
    init_db(engine)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with engine.begin() as conn:
        conn.execute(text(
            """
            INSERT INTO job_tracker (owner_id, job_id, app_status, notes, first_seen_utc, updated_utc)
            VALUES (:o, :j, :s, :n, :f, :u)
            ON CONFLICT (owner_id, job_id) DO UPDATE SET
                app_status = excluded.app_status,
                notes = excluded.notes,
                updated_utc = excluded.updated_utc
            """
        ), {"o": owner_id, "j": job_id, "s": app_status, "n": notes, "f": now, "u": now})


def load_recent_jobs(limit: int = 500, engine: Engine | None = None) -> pd.DataFrame:
    """Load the most recently seen jobs from the DB (for dashboard warm-start)."""
    engine = engine or get_engine()
    init_db(engine)
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT * FROM jobs ORDER BY last_seen_utc DESC LIMIT :lim"
        ), {"lim": limit}).mappings().all()
    return pd.DataFrame(rows)
