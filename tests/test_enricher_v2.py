"""Tests for enrichment v2 extractors."""
from __future__ import annotations

from enricher import (
    extract_experience, extract_notice_period, extract_required_nice_skills,
    extract_education, extract_relocation, extract_visa_note,
    extract_job_function, extract_benefits, extract_deadline,
)


def test_experience_range_and_plus():
    assert extract_experience(None, "We need 3-5 years of experience")[:2] == (3, 5)
    assert extract_experience(None, "5+ years of relevant experience")[:2] == (5, None)
    assert extract_experience("2-4", "")[0] == 2
    assert extract_experience("lt-1", "")[1] == 1
    assert extract_experience("gt-15", "")[0] == 15


def test_notice_period():
    assert "immediate" in extract_notice_period("Immediate joiners preferred")
    assert "30 days" in extract_notice_period("Notice period: 30 days") or "month" in extract_notice_period("Notice period: 1 month")
    assert extract_notice_period("No mention here") == ""


def test_required_nice_split():
    desc = (
        "Requirements:\n- Python and SQL experience\n- AWS certification\n\n"
        "Preferred qualifications:\n- Kubernetes\n- Go language"
    )
    must, nice = extract_required_nice_skills("Engineer", desc, [])
    assert "Python" in must
    assert "Kubernetes" in nice


def test_education_relocation_visa():
    assert "master" in extract_education("Master's degree in CS required").lower()
    assert "Relocation assistance" in extract_relocation("We offer relocation assistance", "Berlin")
    assert "Sponsorship available" in extract_visa_note("Visa sponsorship is available for this role")
    assert "No sponsorship" in extract_visa_note("We do not sponsor visas")


def test_job_function_benefits_deadline():
    assert extract_job_function("Senior Backend Engineer", "Build services") == "Engineering"
    assert "Health insurance" in extract_benefits("We offer health insurance and 401(k)")
    assert extract_deadline("Apply by March 15, 2025", "") == "March 15, 2025"
    assert extract_deadline("No deadline", "2024-06-01") == "2024-07-01"
