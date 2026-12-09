from __future__ import annotations

import re
from typing import Any

from ats_adapters import SUPPORTED_ATS
from ats_adapters.common import build_session

# (ats_name, regex) — first capture group should be the tenant/board slug.
# Ordered: specific patterns before generic ones.
ATS_SIGNATURES: list[tuple[str, str]] = [
    ("greenhouse", r"(?:boards\.greenhouse\.io/(?:embed/job_board\?for=)?|job-boards\.greenhouse\.io/)([A-Za-z0-9_-]+)"),
    ("lever", r"jobs\.lever\.co/([A-Za-z0-9_-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9_-]+)"),
    ("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)|api\.smartrecruiters\.com/v1/companies/([A-Za-z0-9_-]+)"),
    ("workable", r"apply\.workable\.com/([A-Za-z0-9_-]+)"),
    ("workday", r"([A-Za-z0-9_-]+)\.wd\d+\.myworkdayjobs\.com|myworkdayjobs\.com/([A-Za-z0-9_-]+)/"),
    ("recruitee", r"([A-Za-z0-9_-]+)\.recruitee\.com"),
    ("personio", r"([A-Za-z0-9_-]+)\.jobs\.personio\.[a-z.]+"),
    ("teamtailor", r"([A-Za-z0-9_-]+)\.teamtailor\.com"),
    ("bamboohr", r"([A-Za-z0-9_-]+)\.bamboohr\.com"),
    ("icims", r"(?:careers-)?([A-Za-z0-9_-]+)\.icims\.com"),
    ("jobvite", r"jobs\.jobvite\.com/([A-Za-z0-9_-]+)"),
    ("successfactors", r"([A-Za-z0-9_-]+)\.successfactors\.(?:com|eu|ca)"),
]

# Candidate career-page URLs probed per company domain, in order.
def _candidate_urls(domain: str) -> list[str]:
    return [
        f"https://{domain}/careers",
        f"https://{domain}/jobs",
        f"https://careers.{domain}",
        f"https://jobs.{domain}",
        f"https://{domain}/company/careers",
    ]


def _read_limited(resp, max_bytes: int = 400_000) -> str:
    """Read at most max_bytes of a response body and decode as UTF-8."""
    chunks = []
    size = 0
    for chunk in resp.iter_content(chunk_size=65_536):
        chunks.append(chunk)
        size += len(chunk)
        if size >= max_bytes:
            break
    return b"".join(chunks).decode("utf-8", "ignore")


def _match_signatures(haystack: str) -> tuple[str | None, str | None]:
    for ats, pattern in ATS_SIGNATURES:
        m = re.search(pattern, haystack, flags=re.IGNORECASE)
        if m:
            tenant = next((g for g in m.groups() if g), "")
            return ats, tenant
    return None, None


def detect_company(domain: str, session=None, timeout: int = 12) -> dict[str, Any]:
    """Probe a company's career pages and fingerprint the ATS in use.

    Returns {"ats", "tenant", "career_url", "status"} where status is:
      detected    - ATS has a working adapter (SUPPORTED_ATS)
      unsupported - ATS recognized but no adapter yet
      no_careers  - no ATS signature found on any candidate page
    """
    session = session or build_session()
    result: dict[str, Any] = {
        "ats": None,
        "tenant": None,
        "career_url": None,
        "status": "no_careers",
    }
    for url in _candidate_urls(domain):
        try:
            resp = session.get(url, timeout=timeout, allow_redirects=True)
            if resp.status_code != 200:
                continue
            body = _read_limited(resp)
            haystack = body + "\n" + resp.url
            ats, tenant = _match_signatures(haystack)
            if ats:
                result.update({
                    "ats": ats,
                    "tenant": tenant or None,
                    "career_url": resp.url,
                    "status": "detected" if ats in SUPPORTED_ATS else "unsupported",
                })
                return result
        except Exception:
            continue
    return result
