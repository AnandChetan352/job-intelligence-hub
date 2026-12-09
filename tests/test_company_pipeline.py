from __future__ import annotations

import pytest
from sqlalchemy import create_engine

from registry import detector, store
from registry.seed import SEED_COMPANIES


@pytest.fixture()
def engine(tmp_path):
    return create_engine(f"sqlite:///{tmp_path / 'test.db'}")


# ---------- registry store ----------

def test_seed_idempotent(engine):
    n1 = store.seed_companies(SEED_COMPANIES[:5], engine=engine)
    n2 = store.seed_companies(SEED_COMPANIES[:5], engine=engine)
    assert n1 == 5 and n2 == 0
    assert len(store.list_companies(engine=engine)) == 5


def test_detection_roundtrip(engine):
    store.seed_companies([{"name": "Acme", "domain": "acme.com", "country": "US"}], engine=engine)
    store.update_detection("acme.com", "lever", "acme", "https://acme.com/careers", "detected", engine=engine)

    company = store.get_company("acme.com", engine=engine)
    assert company["ats"] == "lever"
    assert company["ats_tenant"] == "acme"
    assert company["detection_status"] == "detected"
    assert company["last_checked_utc"]

    stats = store.coverage_stats(engine=engine)
    assert stats.get("detected") == 1


def test_list_companies_filters(engine):
    store.seed_companies(SEED_COMPANIES[:3], engine=engine)
    store.update_detection("tcs.com", "greenhouse", "tcs", None, "detected", engine=engine)
    assert len(store.list_companies(ats="greenhouse", engine=engine)) == 1
    assert len(store.list_companies(detection_status="unknown", engine=engine)) == 2


# ---------- detector ----------

class FakeResp:
    def __init__(self, url, body, status=200):
        self.url = url
        self.status_code = status
        self._body = body.encode()

    def iter_content(self, chunk_size=65536):
        yield self._body


class FakeSession:
    def __init__(self, mapping):
        self.mapping = mapping

    def get(self, url, timeout=12, allow_redirects=True):
        for prefix, resp in self.mapping.items():
            if url.startswith(prefix):
                return resp
        return FakeResp(url, "", status=404)


def test_detector_finds_lever():
    session = FakeSession({
        "https://acme.com/careers": FakeResp(
            "https://acme.com/careers",
            '<html><script src="https://jobs.lever.co/acme"></script>Open roles</html>',
        )
    })
    result = detector.detect_company("acme.com", session=session)
    assert result["ats"] == "lever"
    assert result["tenant"] == "acme"
    assert result["status"] == "detected"


def test_detector_unsupported_ats():
    session = FakeSession({
        "https://bigco.com/careers": FakeResp(
            "https://bigco.com/careers",
            '<a href="https://jobs.jobvite.com/bigco">Jobs</a>',
        )
    })
    result = detector.detect_company("bigco.com", session=session)
    assert result["ats"] == "jobvite"
    assert result["status"] == "unsupported"


def test_detector_workday_captures_host_and_site():
    session = FakeSession({
        "https://bigco.com/careers": FakeResp(
            "https://bigco.com/careers",
            '<a href="https://bigco.wd5.myworkdayjobs.com/BigcoSite">Jobs</a>',
        )
    })
    result = detector.detect_company("bigco.com", session=session)
    assert result["ats"] == "workday"
    assert result["tenant"] == "bigco.wd5.myworkdayjobs.com/BigcoSite"
    assert result["status"] == "detected"


def test_detector_successfactors_rmkcdn_uses_page_host():
    session = FakeSession({
        "https://careers.wipro.com": FakeResp(
            "https://careers.wipro.com",
            '<img src="https://rmkcdn.successfactors.com/abc/logo.png">',
        )
    })
    result = detector.detect_company("careers.wipro.com", session=session)
    assert result["ats"] == "successfactors"
    assert result["tenant"] == "careers.wipro.com"
    assert result["status"] == "detected"


def test_detector_no_careers():
    session = FakeSession({})
    result = detector.detect_company("nothing.com", session=session)
    assert result["status"] == "no_careers"
    assert result["ats"] is None


# ---------- adapters ----------

def test_greenhouse_mapping(monkeypatch):
    import ats_adapters.greenhouse as gh

    monkeypatch.setattr(gh, "get_json", lambda *a, **k: {
        "jobs": [{
            "id": 1, "title": "Backend Engineer",
            "location": {"name": "Bengaluru"},
            "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
            "content": "<p>Build APIs</p>",
            "updated_at": "2026-12-01T00:00:00Z",
            "departments": [{"name": "Engineering"}],
        }]
    })
    rows = gh.fetch_jobs("acme")
    assert len(rows) == 1
    r = rows[0]
    assert r["title"] == "Backend Engineer"
    assert r["location"] == "Bengaluru"
    assert r["department"] == "Engineering"
    assert "greenhouse" in gh.API


def test_lever_mapping(monkeypatch):
    import ats_adapters.lever as lv

    monkeypatch.setattr(lv, "get_json", lambda *a, **k: [{
        "id": "abc", "text": "Frontend Dev",
        "hostedUrl": "https://jobs.lever.co/acme/abc",
        "applyUrl": "https://jobs.lever.co/acme/abc/apply",
        "descriptionPlain": "React role",
        "createdAt": 1765000000000,
        "categories": {"location": "Remote", "team": "Product", "commitment": "Full-time"},
        "workplaceType": "remote",
    }])
    rows = lv.fetch_jobs("acme")
    assert len(rows) == 1
    assert rows[0]["is_remote"] is True
    assert rows[0]["employment_type"] == "Full-time"
    assert rows[0]["apply_url"].endswith("/apply")


def test_ashby_skips_unlisted(monkeypatch):
    import ats_adapters.ashby as ash

    monkeypatch.setattr(ash, "get_json", lambda *a, **k: {"jobs": [
        {"id": "1", "title": "Shown", "jobUrl": "https://x/1", "isListed": True},
        {"id": "2", "title": "Hidden", "jobUrl": "https://x/2", "isListed": False},
    ]})
    rows = ash.fetch_jobs("acme")
    assert [r["title"] for r in rows] == ["Shown"]


# ---------- company_connectors ----------

def test_matches_terms():
    from company_connectors import _matches_terms
    p = {"title": "Senior Python Developer", "description": "Django and AWS", "location": "Berlin"}
    assert _matches_terms(p, ["python"]) == "python"
    assert _matches_terms(p, ["django", "kubernetes"]) == "django"
    assert _matches_terms(p, ["rust"]) is None


def test_to_common_row_schema():
    from company_connectors import _to_common_row
    company = {"domain": "acme.com", "name": "Acme", "ats": "greenhouse"}
    posting = {
        "title": "Dev", "location": "Remote", "url": "https://x/1",
        "apply_url": "https://x/1/apply", "description": "desc",
        "posted_at": "2026-12-01", "employment_type": "Full-time",
        "is_remote": True, "department": "Eng",
    }
    row = _to_common_row(posting, company, "dev")
    for key in ("source", "search_query", "title", "company", "company_url",
                "location", "is_remote", "job_type", "job_url", "apply_url",
                "description", "tags", "date_posted", "min_salary", "currency"):
        assert key in row, key
    assert row["source"] == "careers:greenhouse"
    assert row["company"] == "Acme"


def test_fetch_one_company_filters(monkeypatch):
    import company_connectors as cc

    company = {"domain": "acme.com", "name": "Acme", "ats": "greenhouse", "ats_tenant": "acme"}
    monkeypatch.setattr(cc, "_resolve_detection", lambda c: {
        "ats": "greenhouse", "tenant": "acme", "career_url": None, "status": "detected",
    })

    class FakeAdapter:
        @staticmethod
        def fetch_jobs(tenant, terms_lower=None):
            return [
                {"title": "Python Backend", "description": "Django", "location": "IN",
                 "url": "https://x/1", "apply_url": "https://x/1", "posted_at": "2026-12-01",
                 "employment_type": "", "is_remote": None, "department": ""},
                {"title": "Sales Manager", "description": "quota", "location": "US",
                 "url": "https://x/2", "apply_url": "https://x/2", "posted_at": "2026-12-01",
                 "employment_type": "", "is_remote": None, "department": ""},
            ]

    monkeypatch.setitem(cc.ADAPTERS, "greenhouse", FakeAdapter)
    rows, health = cc._fetch_one_company(company, ["python"], 10, None)
    assert health.status == "OK"
    assert len(rows) == 1
    assert rows[0]["title"] == "Python Backend"
    assert rows[0]["source"] == "careers:greenhouse"


def test_daily_slice_rotation():
    from company_connectors import _daily_slice
    companies = [{"domain": f"c{i:03d}.example.com"} for i in range(10)]
    # no cap -> unchanged
    assert _daily_slice(companies, None) == companies
    assert len(_daily_slice(companies, 10)) == 10
    day1 = _daily_slice(companies, 4, day=1)
    day2 = _daily_slice(companies, 4, day=2)
    assert len(day1) == 4 and len(day2) == 4
    assert day1 != day2  # different slice each day
    # every company covered within ceil(10/4)=3 days
    covered = {c["domain"] for d in (1, 2, 3) for c in _daily_slice(companies, 4, day=d)}
    assert covered == {c["domain"] for c in companies}


def test_detector_icims_prefers_careers_host():
    session = FakeSession({
        "https://amd.com/careers": FakeResp(
            "https://amd.com/careers",
            '<a href="https://internal-amd.icims.com">Staff login</a>'
            '<a href="https://careers-amd.icims.com/jobs">Jobs</a>',
        )
    })
    result = detector.detect_company("amd.com", session=session)
    assert result["ats"] == "icims"
    assert result["tenant"] == "careers-amd.icims.com"
