"""Adaptive search-term scheduler for the daily scrape.

Holds a broad catalog of role synonyms grouped into daily batches, tracks
per-term yield (rows returned per run) in a ``term_stats`` table, and picks
each day's group with an epsilon-greedy strategy: mostly the highest-yield
group that hasn't run recently, occasionally a random group for exploration.

The stats table lives in the same database as jobs (``storage.get_engine``),
so it works identically on Postgres/Supabase and local SQLite.
"""
from __future__ import annotations

import random
from collections import Counter
from datetime import date

from sqlalchemy import text

# ~10 groups x 4 terms = 40 distinct queries/day-rotation coverage.
# Synonyms are deliberate: boards match on title text, so "Backend Engineer"
# and "Backend Developer" surface mostly different postings.
TERM_GROUPS: list[list[str]] = [
    ["Backend Engineer", "Backend Developer", "SDE", "Server Side Engineer"],
    ["Frontend Engineer", "React Developer", "UI Engineer", "Web Developer"],
    ["Full Stack Developer", "Fullstack Engineer", "MERN Stack", "React Node"],
    ["Data Scientist", "Data Engineer", "ML Engineer", "Analytics Engineer"],
    ["DevOps Engineer", "Platform Engineer", "Site Reliability", "Cloud Engineer"],
    ["React Native", "Flutter Developer", "iOS Developer", "Android Developer"],
    ["QA Engineer", "SDET", "Test Automation", "Quality Engineer"],
    ["Product Manager", "Product Designer", "Technical Program Manager", "Scrum Master"],
    ["AI Engineer", "LLM Engineer", "Generative AI", "Prompt Engineer"],
    ["Security Engineer", "AppSec", "Cybersecurity Analyst", "Penetration Tester"],
    ["Java Developer", ".NET Developer", "Python Developer", "Node.js Developer"],
    ["Engineering Manager", "Tech Lead", "Senior Software Engineer", "Staff Engineer"],
]

EXPLORATION_RATE = 0.2   # fraction of days spent on a random group
MIN_GAP_DAYS = 2         # a group can't repeat within this many days


def _engine():
    from storage import get_engine
    return get_engine()


def _ensure_table(conn) -> None:
    conn.execute(text(
        """
        CREATE TABLE IF NOT EXISTS term_stats (
            term TEXT PRIMARY KEY,
            runs INTEGER NOT NULL DEFAULT 0,
            rows INTEGER NOT NULL DEFAULT 0,
            last_run TEXT
        )
        """
    ))


def _load_stats() -> dict[str, dict]:
    try:
        with _engine().connect() as conn:
            _ensure_table(conn)
            rows = conn.execute(text(
                "SELECT term, runs, rows, last_run FROM term_stats"
            )).fetchall()
        return {r[0]: {"runs": r[1], "rows": r[2], "last_run": r[3]} for r in rows}
    except Exception:
        return {}


def _group_last_run(group: list[str], stats: dict[str, dict]) -> str:
    dates = [stats[t]["last_run"] for t in group if t in stats and stats[t]["last_run"]]
    return max(dates) if dates else ""


def _group_score(group: list[str], stats: dict[str, dict]) -> float:
    """Expected yield = mean rows-per-run across member terms."""
    scores = []
    for t in group:
        s = stats.get(t)
        if s and s["runs"]:
            scores.append(s["rows"] / s["runs"])
    return sum(scores) / len(scores) if scores else 0.0


def pick_group(day: int | None = None) -> list[str]:
    """Choose today's term group.

    Epsilon-greedy: with probability ``EXPLORATION_RATE`` pick a random
    group; otherwise pick the highest-yield group not run within
    ``MIN_GAP_DAYS`` days. Falls back to round-robin when no stats exist.
    """
    day = date.today().timetuple().tm_yday if day is None else day
    stats = _load_stats()

    if not stats:
        return TERM_GROUPS[day % len(TERM_GROUPS)]

    rng = random.Random(day)
    if rng.random() < EXPLORATION_RATE:
        return TERM_GROUPS[rng.randrange(len(TERM_GROUPS))]

    today = date.today()
    eligible = []
    for i, g in enumerate(TERM_GROUPS):
        last = _group_last_run(g, stats)
        if not last:
            # never run -> top priority so every group gets sampled early
            eligible.append((i, g, float("inf")))
            continue
        try:
            gap = (today - date.fromisoformat(last)).days
        except ValueError:
            gap = MIN_GAP_DAYS + 1
        if gap >= MIN_GAP_DAYS:
            eligible.append((i, g, _group_score(g, stats)))
    if not eligible:
        eligible = [(i, g, _group_score(g, stats)) for i, g in enumerate(TERM_GROUPS)]
    # unexplored groups (score 0, never run) sort first by index order via stable sort
    eligible.sort(key=lambda x: -x[2])
    return eligible[0][1]


def record_run(group: list[str], rows: list[dict], run_date: str | None = None) -> None:
    """Persist per-term yield for ``group`` given the raw job rows.

    Rows carry ``search_query`` (the term that matched); joined values like
    "a, b" credit each term an equal share.
    """
    counts: Counter[str] = Counter()
    for row in rows:
        q = str(row.get("search_query") or "").strip()
        if not q:
            continue
        parts = [p.strip() for p in q.split(",") if p.strip()]
        for p in parts:
            counts[p] += 1.0 / len(parts)

    run_date = run_date or date.today().isoformat()
    engine = _engine()
    with engine.begin() as conn:
        _ensure_table(conn)
        for term in group:
            conn.execute(text(
                """
                INSERT INTO term_stats (term, runs, rows, last_run)
                VALUES (:term, 1, :rows, :d)
                ON CONFLICT (term) DO UPDATE SET
                    runs = term_stats.runs + 1,
                    rows = term_stats.rows + :rows,
                    last_run = :d
                """
            ), {"term": term, "rows": counts.get(term, 0), "d": run_date})
