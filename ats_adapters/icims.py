from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urljoin

from ats_adapters.common import build_session

MAX_PAGES = 3
MAX_DETAIL_FETCHES = 20
TAG_RE = re.compile(r"<[^>]+>")
CARD_RE = re.compile(r'<li class="iCIMS_JobCardItem">(.*?)</li>', re.S)


def _strip_html(raw: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.I)
    text = TAG_RE.sub(" ", text)
    return html.unescape(re.sub(r"[ \t]+", " ", text).strip())


def _field(block: str, label: str) -> str:
    m = re.search(
        rf'field-label">{re.escape(label)}</span>\s*<span[^>]*>\s*(.*?)\s*</span>',
        block, re.S,
    )
    return _strip_html(m.group(1)) if m else ""


def _header_field(block: str, name: str) -> str:
    m = re.search(
        rf'iCIMS_JobHeaderField">{re.escape(name)}</dt>\s*<dd[^>]*>\s*<span[^>]*>\s*(.*?)\s*</span>',
        block, re.S,
    )
    return _strip_html(m.group(1)) if m else ""


def _parse_cards(html: str, host: str) -> list[dict]:
    rows = []
    for block in CARD_RE.findall(html):
        m = re.search(r'<a href="([^"]*/jobs/\d+/[^"]*/job[^"]*)"[^>]*>\s*<span[^>]*>.*?<h3[^>]*>\s*(.*?)\s*</h3>', block, re.S)
        if not m:
            continue
        url = urljoin(f"https://{host}", m.group(1).replace("&amp;", "&"))
        desc_m = re.search(r'col-xs-12 description">(.*?)</div>', block, re.S)
        rows.append(
            {
                "external_id": re.search(r"/jobs/(\d+)/", m.group(1)).group(1),
                "title": _strip_html(m.group(2)),
                "location": _field(block, "Job Locations"),
                "url": url,
                "apply_url": url,
                "description": _strip_html(desc_m.group(1)) if desc_m else "",
                "posted_at": "",
                "employment_type": _header_field(block, "Type"),
                "is_remote": None,
                "department": _header_field(block, "Category"),
            }
        )
    return rows


def _candidate_hosts(tenant: str) -> list[str]:
    t = tenant.strip()
    if ".icims.com" in t:
        return [t]
    return [f"{t}.icims.com", f"careers-{t}.icims.com"]


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """iCIMS public career-site search — server-rendered job cards.

    ``tenant`` is the iCIMS host (careers-jaggaer.icims.com) or bare slug.
    Tries {tenant}.icims.com then careers-{tenant}.icims.com.
    """
    session = build_session()
    terms = [t for t in (terms_lower or []) if t]
    last_error: Exception | None = None

    for host in _candidate_hosts(tenant):
        try:
            seen: set[str] = set()
            all_rows: list[dict] = []
            for page in range(1, MAX_PAGES + 1):
                resp = session.get(
                    f"https://{host}/jobs/search",
                    params={"ss": "1", "in_iframe": "1", "page": str(page)},
                    timeout=30,
                )
                resp.raise_for_status()
                rows = _parse_cards(resp.text, host)
                new = [r for r in rows if r["external_id"] not in seen]
                if not new:
                    break
                seen.update(r["external_id"] for r in new)
                all_rows.extend(new)
                if len(rows) < 20:
                    break
            if not all_rows:
                continue

            # Enrich term-matched postings with the full JD (list has ~200-char snippets)
            detail_fetches = 0
            for r in all_rows:
                if detail_fetches >= MAX_DETAIL_FETCHES:
                    break
                blob = f"{r['title']} {r['location']} {r['department']}".lower()
                if terms and not any(t in blob for t in terms):
                    continue
                detail_fetches += 1
                try:
                    d = session.get(r["url"], timeout=20)
                    m = re.search(r'<div class="iCIMS_JobContent">(.*)', d.text, re.S)
                    chunk = m.group(1) if m else d.text
                    chunk = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", chunk, flags=re.S | re.I)
                    r["description"] = _strip_html(chunk)[:8000] or r["description"]
                except Exception:
                    pass
            return all_rows
        except Exception as exc:
            last_error = exc
            continue
    raise last_error or RuntimeError(f"iCIMS careers not found for {tenant}")
