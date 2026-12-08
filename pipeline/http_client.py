"""Shared HTTP client with retries, rate-limit backoff, BOM stripping, and health tracking."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from .config import MAX_RETRIES, REQUEST_TIMEOUT_SECONDS, USER_AGENT


@dataclass
class SourceHealth:
    ok: bool = False
    requests: int = 0
    failures: int = 0
    last_status: int | None = None
    last_latency_ms: int | None = None
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "ok": self.ok,
            "requests": self.requests,
            "failures": self.failures,
        }
        if self.last_status is not None:
            data["lastStatus"] = self.last_status
        if self.last_latency_ms is not None:
            data["lastLatencyMs"] = self.last_latency_ms
        if self.last_error:
            data["lastError"] = self.last_error
        return data


class F1HttpClient:
    """Polite synchronous HTTP client for GitHub Actions pipeline runs."""

    def __init__(self, timeout: float = REQUEST_TIMEOUT_SECONDS) -> None:
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
            },
        )
        self.health: dict[str, SourceHealth] = {}
        self._last_request_ts: dict[str, float] = {}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "F1HttpClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _get_health(self, source: str) -> SourceHealth:
        if source not in self.health:
            self.health[source] = SourceHealth()
        return self.health[source]

    def _pace(self, source: str, min_interval_sec: float) -> None:
        if min_interval_sec <= 0:
            return
        last = self._last_request_ts.get(source, 0.0)
        elapsed = time.monotonic() - last
        if elapsed < min_interval_sec:
            time.sleep(min_interval_sec - elapsed)
        self._last_request_ts[source] = time.monotonic()

    def get_json(
        self,
        source: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        min_interval_sec: float = 0.0,
        strip_bom: bool = False,
        retries: int = MAX_RETRIES,
        allow_404: bool = False,
    ) -> Any | None:
        """Fetch and decode JSON from `url`. Returns None on failure."""
        h = self._get_health(source)
        last_exc: str | None = None

        for attempt in range(retries + 1):
            self._pace(source, min_interval_sec)
            h.requests += 1
            start = time.monotonic()
            try:
                resp = self._client.get(url, params=params)
                latency_ms = int((time.monotonic() - start) * 1000)
                h.last_status = resp.status_code
                h.last_latency_ms = latency_ms

                if resp.status_code == 200:
                    raw = resp.content
                    text = raw.decode("utf-8-sig" if strip_bom else "utf-8", errors="replace")
                    if not text.strip():
                        return None
                    data = json.loads(text)
                    h.ok = True
                    h.last_error = None
                    return data

                if resp.status_code == 404 and allow_404:
                    h.ok = True
                    return None

                # Rate limit or transient server error -> backoff and retry
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                    retry_after = resp.headers.get("Retry-After")
                    wait = float(retry_after) if retry_after and retry_after.isdigit() else (1.5 * (attempt + 1))
                    time.sleep(min(wait, 6.0))
                    continue

                last_exc = f"HTTP {resp.status_code}"
                break
            except (httpx.HTTPError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                last_exc = f"{type(exc).__name__}: {exc}"
                if attempt < retries:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                break

        h.failures += 1
        h.last_error = last_exc
        return None
