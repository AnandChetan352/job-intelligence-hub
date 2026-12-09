"""Auto-discover companies on supported ATS platforms.

Two free sources, no paid APIs:

- crt.sh certificate-transparency logs enumerate subdomains for
  subdomain-based ATSs (Personio, BambooHR, Teamtailor, Recruitee) and
  host-based ATSs (SuccessFactors ``*.jobs.hr.cloud.sap``, Workday
  ``*.myworkdayjobs.com``, iCIMS ``*.icims.com``).
- Common Crawl's URL index archives board URLs for path-based ATSs
  (Greenhouse, Lever, Workable, Ashby); the first path segment is the tenant.

Discovered tenants are stored with pseudo-domains ``{tenant}.{ats}``
(e.g. ``acme.personio``) because the real company domain is unknown.
``company_connectors._resolve_detection`` short-circuits on cached
ats+tenant, so the pseudo-domain is never probed.

CLI: ``python -m registry.discovery [--limit N] [--dry-run]``
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from typing import Any, Iterable
from urllib.parse import urlparse

from ats_adapters.common import build_session
from registry import store

# (ats_name, crt.sh query suffix, board-url template, tenant mode)
# mode "label": tenant is the single subdomain label (acme.jobs.personio.de -> acme)
# mode "host":  tenant is the full hostname — adapters for Workday /
#               SuccessFactors / iCIMS need the ATS host itself.
SUBDOMAIN_ATS: list[tuple[str, str, str, str]] = [
    ("personio", "jobs.personio.de", "https://{tenant}.jobs.personio.de", "label"),
    ("bamboohr", "bamboohr.com", "https://{tenant}.bamboohr.com/careers", "label"),
    ("teamtailor", "teamtailor.com", "https://{tenant}.teamtailor.com/jobs", "label"),
    ("recruitee", "recruitee.com", "https://{tenant}.recruitee.com", "label"),
    ("successfactors", "jobs.hr.cloud.sap", "https://{tenant}", "host"),
    ("workday", "myworkdayjobs.com", "https://{tenant}", "host"),
    ("icims", "icims.com", "https://{tenant}", "host"),
]

# (ats_name, common-crawl host, board-url template)
PATH_ATS: list[tuple[str, str, str]] = [
    ("greenhouse", "boards.greenhouse.io", "https://boards.greenhouse.io/{tenant}"),
    ("lever", "jobs.lever.co", "https://jobs.lever.co/{tenant}"),
    ("workable", "apply.workable.com", "https://apply.workable.com/{tenant}"),
    ("ashby", "jobs.ashbyhq.com", "https://jobs.ashbyhq.com/{tenant}"),
]

SKIP_LABELS = {
    "www", "api", "app", "cdn", "static", "mail", "email", "support", "help",
    "status", "blog", "docs", "dev", "test", "staging", "demo", "m", "go",
    "embed", "widgets", "assets", "img", "images", "ftp", "ns1", "ns2",
}
MIN_TENANT_LEN = 3


def _prettify(slug: str) -> str:
    return re.sub(r"\s+", " ", slug.replace("-", " ").replace("_", " ")).strip().title()


def _valid_tenant(slug: str) -> bool:
    if len(slug) < MIN_TENANT_LEN or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", slug):
        return False
    if slug in SKIP_LABELS or slug.startswith("www"):
        return False
    return True


def _subdomain_tenant(host: str, suffix: str, mode: str = "label") -> str | None:
    """Extract the ATS tenant from a certificate name.

    ``label`` mode returns the single subdomain label (``acme``);
    ``host`` mode returns the full hostname (``nvidia.wd5.myworkdayjobs.com``).
    """
    host = host.strip().lower().lstrip("*.")
    if not host.endswith("." + suffix):
        return None
    prefix = host[: -(len(suffix) + 1)]
    if not prefix or prefix.startswith(".") or prefix.endswith(".") or ".." in prefix:
        return None
    first = prefix.split(".")[0]
    if first in SKIP_LABELS or first.startswith("www"):
        return None
    if mode == "host":
        return host if re.fullmatch(r"[a-z0-9.-]+", host) else None
    # label mode: only one label deep, e.g. acme.jobs.personio.de -> acme
    if "." in prefix:
        return None
    return prefix if _valid_tenant(prefix) else None


def discover_crtsh(session=None, per_ats_limit: int = 5000, delay: float = 1.0,
                   ats_filter: set[str] | None = None) -> dict[str, list[str]]:
    """Enumerate tenant slugs via crt.sh for subdomain-based ATSs."""
    session = session or build_session()
    found: dict[str, list[str]] = {}
    for ats, suffix, _, mode in SUBDOMAIN_ATS:
        if ats_filter and ats not in ats_filter:
            continue
        tenants: set[str] = set()
        data = None
        for attempt in range(3):
            try:
                resp = session.get(
                    "https://crt.sh/",
                    params={"q": f"%.{suffix}", "output": "json"},
                    timeout=60,
                )
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as exc:
                if attempt == 2:
                    print(f"  crt.sh {suffix}: {exc}", file=sys.stderr)
                else:
                    time.sleep(3 * (attempt + 1))
        if data:
            for entry in data:
                for name in str(entry.get("name_value", "")).splitlines():
                    t = _subdomain_tenant(name, suffix, mode)
                    if t:
                        tenants.add(t)
                if len(tenants) >= per_ats_limit:
                    break
        found[ats] = sorted(tenants)
        print(f"  crt.sh {suffix}: {len(tenants)} tenants", file=sys.stderr)
        time.sleep(delay)
    return found


def _latest_cc_index(session) -> str | None:
    try:
        data = session.get("https://index.commoncrawl.org/collinfo.json", timeout=30).json()
        return data[0]["cdx-api"] if data else None
    except Exception as exc:
        print(f"  commoncrawl collinfo: {exc}", file=sys.stderr)
        return None


def _tenant_from_cc_url(url: str, host: str) -> str | None:
    try:
        parsed = urlparse(url)
    except Exception:
        return None
    if parsed.netloc.lower() != host:
        return None
    seg = parsed.path.strip("/").split("/")
    if not seg or not seg[0]:
        return None
    tenant = seg[0].lower()
    return tenant if _valid_tenant(tenant) else None


def discover_commoncrawl(session=None, per_ats_limit: int = 5000,
                         ats_filter: set[str] | None = None) -> dict[str, list[str]]:
    """Extract tenant slugs from Common Crawl's index of ATS board URLs."""
    session = session or build_session()
    index = _latest_cc_index(session)
    if not index:
        return {ats: [] for ats, _, _ in PATH_ATS}

    found: dict[str, list[str]] = {}
    for ats, host, _ in PATH_ATS:
        if ats_filter and ats not in ats_filter:
            continue
        tenants: set[str] = set()
        try:
            resp = session.get(
                index,
                params={
                    "url": f"{host}/*",
                    "output": "json",
                    "filter": "status:200",
                    "collapse": "urlkey",
                },
                timeout=120,
                stream=True,
            )
            resp.raise_for_status()
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                t = _tenant_from_cc_url(rec.get("url", ""), host)
                if t:
                    tenants.add(t)
                if len(tenants) >= per_ats_limit:
                    break
        except Exception as exc:
            print(f"  commoncrawl {host}: {exc}", file=sys.stderr)
        found[ats] = sorted(tenants)
        print(f"  commoncrawl {host}: {len(tenants)} tenants", file=sys.stderr)
    return found


_ATS_MODES = {ats: mode for ats, _, _, mode in SUBDOMAIN_ATS}
_ATS_SUFFIXES = {ats: suffix for ats, suffix, _, _ in SUBDOMAIN_ATS}


def _display_name(ats: str, tenant: str) -> str:
    """Human-friendly company name from a tenant slug or hostname."""
    if _ATS_MODES.get(ats) == "host":
        # strip the ATS suffix, take the first label, drop 'careers-' prefix
        suffix = _ATS_SUFFIXES.get(ats, "")
        host = tenant[: -(len(suffix) + 1)] if suffix and tenant.endswith("." + suffix) else tenant
        label = host.split(".")[0]
        label = re.sub(r"^(careers|jobs|talent)[-_.]", "", label)
        return _prettify(label)
    return _prettify(tenant)


def _domain_for(ats: str, tenant: str) -> str:
    """Host-mode tenants are real hostnames — use them directly as the domain."""
    if _ATS_MODES.get(ats) == "host":
        return tenant
    return f"{tenant}.{ats}"


def _board_url(ats: str, tenant: str) -> str:
    for name, suffix, tmpl, _mode in SUBDOMAIN_ATS:
        if name == ats:
            return tmpl.format(tenant=tenant)
    for name, host, tmpl in PATH_ATS:
        if name == ats:
            return tmpl.format(tenant=tenant)
    return ""


def candidates_from_crtsh(results: dict[str, list[str]]) -> Iterable[dict[str, Any]]:
    for ats, tenants in results.items():
        for tenant in tenants:
            yield {
                "domain": _domain_for(ats, tenant),
                "name": _display_name(ats, tenant),
                "ats": ats,
                "ats_tenant": tenant,
                "career_url": _board_url(ats, tenant),
                "detection_status": "detected",
                "notes": "auto-discovered:crt.sh",
            }


def candidates_from_commoncrawl(results: dict[str, list[str]]) -> Iterable[dict[str, Any]]:
    for ats, tenants in results.items():
        for tenant in tenants:
            yield {
                "domain": f"{tenant}.{ats}",
                "name": _prettify(tenant),
                "ats": ats,
                "ats_tenant": tenant,
                "career_url": _board_url(ats, tenant),
                "detection_status": "detected",
                "notes": "auto-discovered:commoncrawl",
            }


def upsert_discovered(candidates: Iterable[dict[str, Any]], engine=None, dry_run: bool = False) -> int:
    """Insert discovered companies, skipping pseudo-domains that already exist."""
    engine = engine or store.get_engine()
    store.init_registry_db(engine)
    inserted = 0
    seen: set[str] = set()
    batch = []
    for c in candidates:
        if c["domain"] in seen:
            continue
        seen.add(c["domain"])
        batch.append(c)
    if dry_run:
        return len(batch)
    with engine.begin() as conn:
        from sqlalchemy import text
        for c in batch:
            res = conn.execute(text(
                """
                INSERT INTO companies (name, domain, country, career_url, ats, ats_tenant,
                                       detection_status, notes)
                VALUES (:name, :domain, '', :career_url, :ats, :ats_tenant, :detection_status, :notes)
                ON CONFLICT (domain) DO NOTHING
                """
            ), c)
            inserted += res.rowcount or 0
    return inserted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Discover companies on supported ATS platforms.")
    parser.add_argument("--limit", type=int, default=5000, help="Max tenants per ATS per source")
    parser.add_argument("--dry-run", action="store_true", help="Count candidates without inserting")
    parser.add_argument("--skip-crtsh", action="store_true")
    parser.add_argument("--skip-cc", action="store_true")
    parser.add_argument("--ats", default="",
                        help="Comma-separated ATS names to limit discovery (e.g. workday,greenhouse)")
    args = parser.parse_args(argv)
    ats_filter = {a.strip() for a in args.ats.split(",") if a.strip()} or None

    session = build_session()
    total = 0

    if not args.skip_crtsh:
        print("crt.sh subdomain enumeration...", file=sys.stderr)
        crt = discover_crtsh(session, per_ats_limit=args.limit, ats_filter=ats_filter)
        n = upsert_discovered(candidates_from_crtsh(crt), dry_run=args.dry_run)
        total += n
        print(f"crt.sh: {n} companies {'would be ' if args.dry_run else ''}inserted", file=sys.stderr)

    if not args.skip_cc:
        print("Common Crawl index queries...", file=sys.stderr)
        cc = discover_commoncrawl(session, per_ats_limit=args.limit, ats_filter=ats_filter)
        n = upsert_discovered(candidates_from_commoncrawl(cc), dry_run=args.dry_run)
        total += n
        print(f"commoncrawl: {n} companies {'would be ' if args.dry_run else ''}inserted", file=sys.stderr)

    print(f"Total: {total}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
