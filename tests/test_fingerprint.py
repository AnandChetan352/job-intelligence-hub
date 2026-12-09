"""Fingerprint dedup tests — location is part of the key."""
from __future__ import annotations

from enricher import make_job_fingerprint


def test_same_company_title_different_location_differ():
    a = make_job_fingerprint("Acme", "Backend Engineer", "https://x/1", "Berlin, Germany")
    b = make_job_fingerprint("Acme", "Backend Engineer", "https://x/1", "Bangalore, India")
    assert a != b


def test_location_normalization():
    a = make_job_fingerprint("Acme", "Dev", "https://x", "New York, NY")
    b = make_job_fingerprint("Acme", "Dev", "https://x", "new york ny")
    assert a == b


def test_empty_location_still_dedupes():
    a = make_job_fingerprint("Acme", "Dev", "", "")
    b = make_job_fingerprint("Acme", "Dev", "", "")
    assert a == b


def test_url_fallback_when_no_company_title():
    a = make_job_fingerprint("", "", "https://x/job/1", "Berlin")
    b = make_job_fingerprint("", "", "https://x/job/1", "Berlin")
    assert a == b
