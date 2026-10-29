from __future__ import annotations

import json
import logging
import random
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

LOG = logging.getLogger(__name__)


def get_json(url: str, params: dict | None = None, method: str = "GET", body: dict | None = None,
             headers: dict | None = None, max_attempts: int = 5) -> tuple[dict, dict]:
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params, doseq=True)
    payload = json.dumps(body).encode() if method == "POST" else None
    safe_headers = {"Accept": "application/json", "User-Agent": "MaatiTrace-Acquisition/0.1",
                    **({"Content-Type": "application/json"} if payload else {}), **(headers or {})}
    for attempt in range(max_attempts):
        try:
            with urlopen(Request(url, data=payload, headers=safe_headers, method=method), timeout=90) as response:
                return json.load(response), dict(response.headers)
        except (HTTPError, URLError) as exc:
            code = getattr(exc, "code", None)
            if attempt == max_attempts - 1 or code not in (None, 429, 500, 502, 503, 504):
                raise
            retry = (getattr(exc, "headers", {}) or {}).get("Retry-After")
            delay = min(60, float(retry) if retry and retry.isdigit() else 2 ** attempt)
            LOG.warning("http_retry", extra={"attempt": attempt + 1, "status": code})
            time.sleep(delay + random.random() / 2)
    raise RuntimeError("HTTP attempts exhausted")
