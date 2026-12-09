"""Tests for registry.discovery parsing logic (no network)."""
from __future__ import annotations

from registry import discovery


def test_subdomain_tenant_extraction():
    assert discovery._subdomain_tenant("acme.jobs.personio.de", "jobs.personio.de") == "acme"
    assert discovery._subdomain_tenant("acme.bamboohr.com", "bamboohr.com") == "acme"
    assert discovery._subdomain_tenant("acme.careers.teamtailor.com", "teamtailor.com") is None
    assert discovery._subdomain_tenant("www.bamboohr.com", "bamboohr.com") is None
    assert discovery._subdomain_tenant("api.recruitee.com", "recruitee.com") is None


def test_valid_tenant_filters():
    assert discovery._valid_tenant("acme-corp")
    assert not discovery._valid_tenant("ab")
    assert not discovery._valid_tenant("www")
    assert not discovery._valid_tenant("bad slug!")


def test_cc_url_tenant_extraction():
    assert discovery._tenant_from_cc_url(
        "https://boards.greenhouse.io/netflix/jobs/123", "boards.greenhouse.io"
    ) == "netflix"
    assert discovery._tenant_from_cc_url(
        "https://jobs.lever.co/acme/abc-def", "jobs.lever.co"
    ) == "acme"
    assert discovery._tenant_from_cc_url(
        "https://example.com/jobs", "boards.greenhouse.io"
    ) is None
    assert discovery._tenant_from_cc_url(
        "https://boards.greenhouse.io/embed/job_board", "boards.greenhouse.io"
    ) is None  # 'embed' is in SKIP_LABELS


def test_prettify():
    assert discovery._prettify("acme-corp") == "Acme Corp"


def test_candidates_shape():
    rows = list(discovery.candidates_from_crtsh({"personio": ["acme", "globex"]}))
    assert len(rows) == 2
    r = rows[0]
    assert r["domain"] == "acme.personio"
    assert r["ats"] == "personio"
    assert r["ats_tenant"] == "acme"
    assert r["detection_status"] == "detected"
    assert "personio.de" in r["career_url"]


def test_upsert_dry_run(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    import registry.store as store

    engine = create_engine(f"sqlite:///{tmp_path}/t.db")
    store.init_registry_db(engine)
    cands = list(discovery.candidates_from_commoncrawl({"lever": ["acme", "acme", "beta"]}))
    # dedupe: 'acme' appears once
    assert discovery.upsert_discovered(cands, engine=engine, dry_run=True) == 2
    n = discovery.upsert_discovered(cands, engine=engine)
    assert n == 2
    # second run inserts nothing (ON CONFLICT DO NOTHING)
    assert discovery.upsert_discovered(cands, engine=engine) == 0
