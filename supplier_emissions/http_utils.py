import hashlib
import html
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


class HttpClient:
    """Shared session with retries, per-host rate limits, and an on-disk JSON cache."""

    DEFAULT_INTERVALS = {
        "data.sec.gov": 0.12, "www.sec.gov": 0.12,           # SEC fair-access: <=10 req/s
        "api.opencorporates.com": 1.0,
        "api.company-information.service.gov.uk": 0.55,     # 600 req / 5 min
    }

    def __init__(self, cache_dir: Path, user_agent: str, ttl_days: int = 30):
        self.session = requests.Session()
        retry = Retry(total=4, backoff_factor=1.0, status_forcelist=[429, 500, 502, 503, 504],
                      allowed_methods=["GET", "POST"])
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.headers["User-Agent"] = user_agent
        self.cache_dir = cache_dir
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl = ttl_days * 86400
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def _throttle(self, url: str):
        host = urlparse(url).netloc
        gap = self.DEFAULT_INTERVALS.get(host, 0.0)
        with self._lock:
            wait = self._last.get(host, 0) + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()

    def _cache_path(self, method, url, params, body) -> Path:
        raw = json.dumps([method, url, params, body], sort_keys=True, default=str)
        return self.cache_dir / (hashlib.sha256(raw.encode()).hexdigest() + ".json")

    def request_json(self, method, url, *, params=None, json_body=None, auth=None, use_cache=True):
        path = self._cache_path(method, url, params, json_body)
        if use_cache and path.exists() and time.time() - path.stat().st_mtime < self.ttl:
            return json.loads(path.read_text())
        self._throttle(url)
        r = self.session.request(method, url, params=params, json=json_body, auth=auth, timeout=30)
        if r.status_code == 404:
            data = None
        else:
            r.raise_for_status()
            data = r.json()
        if use_cache:
            path.write_text(json.dumps(data))
        return data

    def get_json(self, url, **kw):
        return self.request_json("GET", url, **kw)

    def post_json(self, url, body, **kw):
        return self.request_json("POST", url, json_body=body, **kw)

    def get_text(self, url: str, max_chars: int = 2_000_000) -> str:
        self._throttle(url)
        r = self.session.get(url, timeout=20)
        r.raise_for_status()
        return r.text[:max_chars]


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()