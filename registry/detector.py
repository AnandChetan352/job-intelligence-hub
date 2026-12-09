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
    # Workday: capture 'host/site' together — the CXS API needs both.
    ("workday", r"([a-z0-9][a-z0-9-]*\.wd\d+\.myworkdayjobs\.com/[A-Za-z0-9_-]+)"),
    ("recruitee", r"([A-Za-z0-9_-]+)\.recruitee\.com"),
    ("personio", r"([A-Za-z0-9_-]+)\.jobs\.personio\.[a-z.]+"),
    ("teamtailor", r"([A-Za-z0-9_-]+)\.teamtailor\.com"),
    ("bamboohr", r"([A-Za-z0-9_-]+)\.bamboohr\.com"),
    # SuccessFactors: tenant is the career-site HOST (custom RMK domains like
    # careers.wipro.com, *.jobs.hr.cloud.sap, *.successfactors.*). The bare
    # rmkcdn marker carries no group -> tenant stays empty and detect_company
    # falls back to the probed page's own host.
    ("successfactors", r"([a-z0-9][a-z0-9-]*(?:\.jobs\.hr\.cloud\.sap|\.successfactors\.(?:com|eu|ca)))"),
    ("successfactors", r"rmkcdn\.successfactors\.com"),
    # iCIMS: prefer public careers/jobs hosts — internal-*.icims.com links
    # are login portals with no public job board.
    ("icims", r"((?:careers|jobs)-[a-z0-9][a-z0-9-]*\.icims\.com)"),
    ("icims", r"([a-z0-9][a-z0-9-]*\.icims\.com)"),
    ("jobvite", r"jobs\.jobvite\.com/([A-Za-z0-9_-]+)"),
]

# Candidate career-page URLs probed per company domain, in order.
# Subdomains first: careers./jobs. hosts are far more likely to be the
# actual ATS tenant than marketing pages that merely link to ATS asset
# domains (e.g. performancemanager5.successfactors.eu).
def _candidate_urls(domain: str) -> list[str]:
    return [
        f"https://careers.{domain}",
        f"https://jobs.{domain}",
        f"https://{domain}/careers",
        f"https://{domain}/jobs",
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
                # SuccessFactors RMK sites on custom domains only leave the
                # rmkcdn marker in the HTML — the ATS host is the page itself.
                # Priority: rmkcdn marker > empty tenant > matched SF host
                # (matched hosts can be unrelated asset links like
                # performancemanager5.successfactors.eu).
                if ats == "successfactors":
                    from urllib.parse import urlparse
                    page_host = urlparse(resp.url).netloc
                    if ("rmkcdn.successfactors.com" in body.lower()
                            or not tenant or tenant.startswith(("rmkcdn.", "cdn."))):
                        tenant = page_host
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
