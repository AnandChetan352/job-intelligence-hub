"""Tests for ATS wave-2 adapters (fixture payloads, no network)."""
from __future__ import annotations

import pytest

from ats_adapters import ADAPTERS, SUPPORTED_ATS
from ats_adapters import workable, personio, teamtailor, bamboohr, recruitee


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        if isinstance(payload, bytes):
            self.content = payload
        else:
            import json
            self.content = json.dumps(payload).encode()

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, routes):
        self.routes = routes

    def get(self, url, params=None, timeout=None):
        for key, payload in self.routes.items():
            if key in url:
                return _Resp(payload)
        raise RuntimeError(f"no route for {url}")


def _patch(monkeypatch, adapter, routes):
    session = _FakeSession(routes)
    monkeypatch.setattr(adapter, "build_session", lambda: session)


def test_adapters_registered():
    assert set(SUPPORTED_ATS) == {
        "greenhouse", "lever", "ashby", "smartrecruiters",
        "workable", "personio", "teamtailor", "bamboohr", "recruitee",
        "successfactors", "workday", "icims",
    }
    assert len(ADAPTERS) == 12


def test_workable_parse(monkeypatch):
    payload = {
        "name": "Acme",
        "jobs": [{
            "shortcode": "ENG-1", "title": "Backend Engineer",
            "locations": [{"city": "Berlin", "country": "Germany"}],
            "telecommuting": True, "employment_type": "Full-time",
            "published_on": "2024-05-01", "url": "https://apply.workable.com/acme/j/ENG-1",
            "application_url": "https://apply.workable.com/acme/j/ENG-1/apply",
            "description": "<p>Build APIs</p>", "department": "Engineering",
        }],
    }
    _patch(monkeypatch, workable, {"apply.workable.com": payload})
    rows = workable.fetch_jobs("acme")
    assert len(rows) == 1
    assert rows[0]["external_id"] == "ENG-1"
    assert rows[0]["is_remote"] is True
    assert "Berlin" in rows[0]["location"]
    assert rows[0]["apply_url"].endswith("/apply")


def test_teamtailor_parse_and_pagination(monkeypatch):
    page1 = {
        "items": [{
            "id": 1, "title": "Designer", "url": "https://acme.teamtailor.com/jobs/1",
            "date_published": "2024-06-01",
            "content_html": "<p>Design things</p>",
            "_jobposting": {
                "identifier": {"value": "tt-1"},
                "employmentType": "FULL_TIME",
                "jobLocation": [{"address": {"addressLocality": "Lisbon", "addressCountry": "Portugal"}}],
            },
        }],
        "next_url": "https://acme.teamtailor.com/jobs.json?page=2",
    }
    page2 = {"items": [], "next_url": None}
    calls = []

    class _Sess:
        def get(self, url, params=None, timeout=None):
            calls.append(url)
            return _Resp(page1 if len(calls) == 1 else page2)

    monkeypatch.setattr(teamtailor, "build_session", lambda: _Sess())
    rows = teamtailor.fetch_jobs("acme")
    assert len(calls) == 2
    assert len(rows) == 1
    assert rows[0]["employment_type"] == "Full-time"
    assert "Lisbon" in rows[0]["location"]


def test_bamboohr_detail_fetch_only_for_matches(monkeypatch):
    listing = {"result": [
        {"id": 10, "jobOpeningName": "Python Dev", "departmentLabel": "Eng",
         "employmentStatusLabel": "Full-Time", "isRemote": True,
         "location": {"city": "Remote", "country": "US"}},
        {"id": 11, "jobOpeningName": "Chef", "location": {"city": "NYC"}},
    ]}
    detail = {"result": {"jobOpening": {"description": "<p>Python role</p>", "datePosted": "2024-05-02"}}}
    calls = []

    class _Sess:
        def get(self, url, params=None, timeout=None):
            calls.append(url)
            if url.endswith("/careers/list"):
                return _Resp(listing)
            return _Resp(detail)

    monkeypatch.setattr(bamboohr, "build_session", lambda: _Sess())
    rows = bamboohr.fetch_jobs("acme", ["python"])
    assert len(rows) == 1
    assert rows[0]["external_id"] == "10"
    assert rows[0]["is_remote"] is True
    assert "Python role" in rows[0]["description"]
    assert len(calls) == 2  # list + 1 detail (Chef filtered out)


def test_recruitee_salary_and_remote(monkeypatch):
    payload = {"offers": [{
        "guid": "g1", "title": "PM", "city": "Amsterdam",
        "locations": [{"city": "Amsterdam", "country": "Netherlands"}],
        "department": "Product", "employment_type_code": "full_time",
        "remote": True, "published_at": "2024-04-01T00:00:00Z",
        "careers_url": "https://acme.recruitee.com/o/g1",
        "description": "<p>Desc</p>", "requirements": "<p>Reqs</p>",
        "salary": {"min": 50000, "max": 70000, "currency": "EUR", "period": "yearly"},
    }]}
    _patch(monkeypatch, recruitee, {"api/offers": payload})
    rows = recruitee.fetch_jobs("acme")
    assert rows[0]["min_salary"] == 50000
    assert rows[0]["currency"] == "EUR"
    assert rows[0]["is_remote"] is True
    assert "Reqs" in rows[0]["description"]


PERSONIO_XML = b"""<?xml version="1.0"?>
<workzag-jobs>
  <position>
    <id>123</id><name>Backend Dev</name>
    <office>Berlin</office>
    <jobDescriptions><jobDescription><name>en</name><value><![CDATA[<p>Java role</p>]]></value></jobDescription></jobDescriptions>
    <employmentType>permanent</employmentType><seniority>experienced</seniority>
    <yearsOfExperience>3-5</yearsOfExperience><createdAt>2024-05-01T10:00:00Z</createdAt>
  </position>
</workzag-jobs>"""


def test_personio_xml_feed(monkeypatch):
    class _Sess:
        def get(self, url, params=None, timeout=None):
            assert ".jobs.personio.de" in url
            return _Resp(PERSONIO_XML)
    monkeypatch.setattr(personio, "build_session", lambda: _Sess())
    rows = personio.fetch_jobs("acme")
    assert len(rows) == 1
    assert rows[0]["external_id"] == "123"
    assert rows[0]["experience"] == "3-5"
    assert "Java role" in rows[0]["description"]
    assert rows[0]["url"].endswith("/job/123")
