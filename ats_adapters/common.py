from __future__ import annotations

import re
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

HEADERS = {
    "User-Agent": "JobIntelligenceHub/2.0 (Company Career Crawler)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def build_session() -> requests.Session:
    session = requests.Session()
    retries = Retry(total=1, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retries))
    session.headers.update(HEADERS)
    return session


def get_json(session: requests.Session, url: str, params: dict | None = None, timeout: int = 20) -> Any:
    resp = session.get(url, params=params, timeout=timeout)
    resp.raise_for_status()
    return resp.json()
