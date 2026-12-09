from __future__ import annotations

import xml.etree.ElementTree as ET

from ats_adapters.common import build_session

TLDS = ("de", "com")


def _feed_url(tenant: str, tld: str) -> str:
    return f"https://{tenant}.jobs.personio.{tld}/xml"


def _parse_feed(xml_bytes: bytes) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    rows = []
    for pos in root.iter("position"):
        desc_parts = [
            (d.findtext("value") or "")
            for d in pos.iter("jobDescription")
        ]
        offices = [pos.findtext("office") or ""]
        offices += [o.text or "" for o in pos.iter("additionalOffice")]
        rows.append(
            {
                "external_id": pos.findtext("id", ""),
                "title": pos.findtext("name", ""),
                "location": ", ".join(o for o in offices if o),
                "url": "",
                "apply_url": "",
                "description": "\n".join(desc_parts),
                "posted_at": str(pos.findtext("createdAt", ""))[:10],
                "employment_type": pos.findtext("employmentType", "") or "",
                "is_remote": None,
                "department": pos.findtext("department", "") or pos.findtext("recruitingCategory", "") or "",
                "seniority": pos.findtext("seniority", "") or "",
                "experience": pos.findtext("yearsOfExperience", "") or "",
            }
        )
    return rows


def fetch_jobs(tenant: str, terms_lower: list[str] | None = None) -> list[dict]:
    """Personio public XML feed — tries .de then .com career-site domains."""
    session = build_session()
    last_exc: Exception | None = None
    for tld in TLDS:
        try:
            resp = session.get(_feed_url(tenant, tld), params={"language": "en"}, timeout=30)
            resp.raise_for_status()
            rows = _parse_feed(resp.content)
            for r in rows:
                r["url"] = f"https://{tenant}.jobs.personio.{tld}/job/{r['external_id']}"
                r["apply_url"] = r["url"]
            return rows
        except Exception as exc:
            last_exc = exc
    raise last_exc or RuntimeError(f"Personio feed unavailable for {tenant}")
