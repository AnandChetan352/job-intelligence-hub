"""Tests for ATS wave-3 adapters (successfactors, workday, icims) — fixtures only."""
from __future__ import annotations

from ats_adapters import ADAPTERS, SUPPORTED_ATS
from ats_adapters import successfactors, workday, icims


class _Resp:
    def __init__(self, payload=None, text="", status=200):
        self._payload = payload
        self.text = text
        self.status_code = status
        self.content = text.encode() if isinstance(text, str) else (payload or b"")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")

    def json(self):
        return self._payload


SF_PAGE = {
    "totalJobs": 2,
    "jobSearchResult": [
        {"response": {
            "id": "100", "unifiedStandardTitle": "Backend Engineer",
            "unifiedUrlTitle": "Backend-Engineer", "urlTitle": "Backend-Engineer",
            "unifiedStandardStart": "2/27/26",
            "jobLocationShort": ["Bengaluru, India<br/>"],
            "jobLocationCountry": ["India"],
            "custRMKMappingPicklist": ["Engineering"],
            "supportedLocales": ["en_US"],
        }},
        {"response": {
            "id": "200", "unifiedStandardTitle": "Sales Manager",
            "unifiedUrlTitle": "Sales-Manager",
            "unifiedStandardStart": "3/1/26",
            "jobLocationShort": ["New York, USA<br/>"],
            "supportedLocales": ["en_US"],
        }},
    ],
}

ICIMS_PAGE = """
<ul class="container-fluid iCIMS_JobsTable">
<li class="iCIMS_JobCardItem">
<div class="row">
<div class="col-xs-6 header left"><span class="sr-only field-label">Job Locations</span><span >US-NC-Durham</span></div>
<div class="col-xs-12 title"><a href="https://careers-x.icims.com/jobs/4359/some-job/job?in_iframe=1" class="iCIMS_Anchor" title="4359 - Some Job"><span class="sr-only field-label">Job Title</span><h3 >Some Job</h3></a></div>
<div class="col-xs-12 description">A short snippet about the role.</div>
<div class="col-xs-12 additionalFields"><dl class="iCIMS_JobHeaderGroup">
<div class="iCIMS_JobHeaderTag"><dt class="iCIMS_JobHeaderField">Category</dt><dd class="iCIMS_JobHeaderData"><span >Engineering</span></dd></div>
<div class="iCIMS_JobHeaderTag"><dt class="iCIMS_JobHeaderField">Type</dt><dd class="iCIMS_JobHeaderData"><span >Regular Full-Time</span></dd></div>
</dl></div>
</div></li>
</ul>"""

WD_PAGE = {
    "total": 1,
    "jobPostings": [{
        "title": "Platform Engineer", "externalPath": "/job/US-CA/Site/job_123",
        "locationsText": "US-CA", "postedOn": "Posted Today", "bulletFields": ["JR1"],
    }],
}


def test_wave3_adapters_registered():
    assert {"successfactors", "workday", "icims"} <= set(SUPPORTED_ATS)
    assert len(ADAPTERS) == 12


def test_successfactors_parse(monkeypatch):
    class _Sess:
        def get(self, url, **kw):
            return _Resp(text="<html>locale en_US en_GB</html>")
        def post(self, url, json=None, **kw):
            return _Resp(payload=SF_PAGE)
    monkeypatch.setattr(successfactors, "build_session", lambda: _Sess())
    rows = successfactors.fetch_jobs("careers.example.com")
    assert len(rows) == 2
    assert rows[0]["external_id"] == "100"
    assert rows[0]["posted_at"] == "2026-02-27"
    assert "Bengaluru" in rows[0]["location"]
    assert rows[0]["url"].endswith("/100-en_US")
    assert rows[0]["department"] == "Engineering"


def test_workday_parse(monkeypatch):
    class _Sess:
        def get(self, url, **kw):
            return _Resp(payload={"jobPostingInfo": {"jobDescription": "<p>Build things</p>", "startDate": "2026-12-01"}})
        def post(self, url, json=None, **kw):
            return _Resp(payload=WD_PAGE)
    monkeypatch.setattr(workday, "build_session", lambda: _Sess())
    rows = workday.fetch_jobs("acme.wd5.myworkdayjobs.com/AcmeSite", ["engineer"])
    assert len(rows) == 1
    assert rows[0]["title"] == "Platform Engineer"
    assert "myworkdayjobs.com" in rows[0]["url"]
    assert rows[0]["description"]  # detail fetched for matched term


def test_workday_site_discovery_fallback(monkeypatch):
    class _Sess:
        def get(self, url, **kw):
            if url.endswith("/"):
                return _Resp(text='<a href="/AcmeSite">Careers</a>')
            return _Resp(payload={"jobPostingInfo": {}})
        def post(self, url, json=None, **kw):
            assert "/wday/cxs/acme/AcmeSite/jobs" in url
            return _Resp(payload=WD_PAGE)
    monkeypatch.setattr(workday, "build_session", lambda: _Sess())
    rows = workday.fetch_jobs("acme.wd5.myworkdayjobs.com")
    assert len(rows) == 1


def test_icims_parse(monkeypatch):
    class _Sess:
        def get(self, url, **kw):
            if "/job?" in url or "/job?" in str(kw.get("params", "")):
                return _Resp(text="<html><div class=\"iCIMS_JobContent\"><p>Full JD here</p></div></html>")
            return _Resp(text=ICIMS_PAGE)
    monkeypatch.setattr(icims, "build_session", lambda: _Sess())
    rows = icims.fetch_jobs("careers-x.icims.com")
    assert len(rows) == 1
    assert rows[0]["external_id"] == "4359"
    assert rows[0]["title"] == "Some Job"
    assert rows[0]["location"] == "US-NC-Durham"
    assert rows[0]["employment_type"] == "Regular Full-Time"


def test_icims_bare_slug_tries_careers_host(monkeypatch):
    calls = []
    class _Sess:
        def get(self, url, **kw):
            calls.append(url)
            if "jaggaer.icims.com" in url and "careers-" not in url:
                return _Resp(text="", status=404)
            return _Resp(text=ICIMS_PAGE)
    monkeypatch.setattr(icims, "build_session", lambda: _Sess())
    rows = icims.fetch_jobs("jaggaer", ["engineer"])
    assert rows and any("careers-jaggaer" in u for u in calls)


RMK_SEARCH_HTML = """
<html><body>
<table><tbody>
<tr class="data-row">
<td class="colTitle" headers="hdrTitle">
<span class="jobTitle hidden-phone">
<a href="/job/Berlin-Backend-Engineer/12345/" class="jobTitle-link">Backend Engineer</a>
</span></td>
<td class="colLocation hidden-phone"><span class="jobLocation">Berlin, DE</span></td>
<td class="colDate hidden-phone"><span class="jobDate">Dec 9, 2026</span></td>
</tr>
</tbody></table>
<span class="paginationLabel">Results <b>1 - 1</b> of <b>1</b></span>
</body></html>"""


def test_successfactors_rmk_html_fallback(monkeypatch):
    """CSB endpoint empty -> legacy RMK /search/ HTML is parsed instead."""
    class _Sess:
        def get(self, url, **kw):
            if "/job/" in url:
                return _Resp(text='<div itemprop="description"><p>Full JD</p></div>')
            return _Resp(text=RMK_SEARCH_HTML)
        def post(self, url, json=None, **kw):
            return _Resp(payload={"jobSearchResult": []})
    monkeypatch.setattr(successfactors, "build_session", lambda: _Sess())
    rows = successfactors.fetch_jobs("careers.example.com", ["engineer"])
    assert len(rows) == 1
    assert rows[0]["title"] == "Backend Engineer"
    assert rows[0]["location"] == "Berlin, DE"
    assert rows[0]["posted_at"] == "2026-12-09"
    assert rows[0]["url"].endswith("/job/Berlin-Backend-Engineer/12345/")
    assert "Full JD" in rows[0]["description"]
