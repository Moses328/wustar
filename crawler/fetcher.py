"""HTTP data fetching layer with httpx HTTP/1.1 session reuse, polite jitter, and exponential backoff."""

from __future__ import annotations

import logging
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

try:
    import httpx
except ImportError:  # pragma: no cover - optional fallback for bare stdlib environments
    httpx = None  # type: ignore[assignment]

from .config import (
    ARCHIVE_NEXT_TEMPLATE,
    ARCHIVE_OVER_TEMPLATE,
    BFDATA_ENDPOINT,
    BFDATA_FALLBACK_ENDPOINT,
    CROWN_GOAL_XML_ENDPOINT,
    GOAL_XML_TEMPLATE,
    ScraperConfig,
)

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({403, 408, 425, 429, 500, 502, 503, 504})
_CHARSET_RE = re.compile(r"charset=([A-Za-z0-9_\-]+)", flags=re.IGNORECASE)


def decode_response_bytes(
    raw: bytes,
    content_type: str = "",
    force_encoding: str | None = None,
) -> str:
    """
    Safely decode HTTP response bytes across UTF-8 (with or without BOM) and GB2312/GBK/GB18030.
    """
    if force_encoding:
        return raw.decode(force_encoding, errors="replace").lstrip("\ufeff")

    m = _CHARSET_RE.search(content_type or "")
    declared = m.group(1).lower() if m else ""

    if declared in {"gb2312", "gbk", "gb18030"}:
        return raw.decode("gb18030", errors="replace").lstrip("\ufeff")

    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig").lstrip("\ufeff")

    try:
        return raw.decode("utf-8").lstrip("\ufeff")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace").lstrip("\ufeff")


class FetchError(RuntimeError):
    """Raised when an HTTP endpoint fails after exhausting all retry attempts."""


class TitanFetcher:
    """
    Thread-safe HTTP/1.1 client using `httpx.Client` connection pooling,
    configurable polite random delays (1.5-4.0s), and exponential backoff retries.
    """

    def __init__(
        self,
        config: ScraperConfig,
        transport: object | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self._sleep = sleep_fn
        self._delay_lock = threading.Lock()
        self._request_count = 0

        if httpx is not None:
            self._client: httpx.Client | None = httpx.Client(
                http2=False,
                headers=self.config.headers,
                timeout=httpx.Timeout(self.config.request_timeout_seconds),
                follow_redirects=True,
                limits=httpx.Limits(max_connections=24, max_keepalive_connections=16),
                transport=transport,  # type: ignore[arg-type]
            )
        else:  # pragma: no cover
            self._client = None

    def close(self) -> None:
        if self._client is not None:
            self._client.close()

    def __enter__(self) -> TitanFetcher:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _polite_delay(self) -> None:
        """Apply random jitter delay between requests when polite_delay_enabled is active."""
        with self._delay_lock:
            should_delay = (
                self.config.polite_delay_enabled
                and self._request_count > 0
                and self.config.max_delay_seconds > 0
            )
            self._request_count += 1
            if not should_delay:
                return
            delay = random.uniform(self.config.min_delay_seconds, self.config.max_delay_seconds)
            logger.info("Polite jitter delay: sleeping %.2fs before next request", delay)
            self._sleep(delay)

    def _compute_backoff(self, attempt: int, retry_after_header: str | None = None) -> float:
        if retry_after_header:
            try:
                parsed = float(retry_after_header.strip())
                if parsed > 0:
                    return min(parsed, self.config.backoff_max_seconds)
            except ValueError:
                pass
        exp = self.config.backoff_base_seconds * (2 ** attempt)
        jitter = random.uniform(0.25, 1.1)
        return min(exp + jitter, self.config.backoff_max_seconds)

    def get_raw(
        self,
        url: str,
        params: dict[str, str] | None = None,
        timeout: float | None = None,
        extra_headers: dict[str, str] | None = None,
        max_retries: int | None = None,
    ) -> tuple[bytes, str]:
        """Fetch raw response bytes and Content-Type header with retry and session reuse."""
        self._polite_delay()
        retries = self.config.max_retries if max_retries is None else max_retries
        req_timeout = timeout if timeout is not None else self.config.request_timeout_seconds

        if self._client is not None and httpx is not None:
            last_exc: Exception | None = None
            for attempt in range(retries + 1):
                try:
                    resp = self._client.get(
                        url,
                        params=params,
                        headers=extra_headers,
                        timeout=req_timeout,
                    )
                    if resp.status_code in RETRYABLE_STATUS_CODES:
                        wait_s = self._compute_backoff(attempt, resp.headers.get("Retry-After"))
                        logger.warning(
                            "HTTP %d from %s (attempt %d/%d). Backing off %.2fs.",
                            resp.status_code,
                            url,
                            attempt + 1,
                            retries + 1,
                            wait_s,
                        )
                        last_exc = FetchError(f"HTTP {resp.status_code} for {url}")
                        if attempt < retries:
                            self._sleep(wait_s)
                            continue
                        raise last_exc

                    resp.raise_for_status()
                    return resp.content, resp.headers.get("Content-Type", "")

                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    wait_s = self._compute_backoff(attempt)
                    logger.warning(
                        "Network/timeout error on %s (%s: %s) [attempt %d/%d]. Backing off %.2fs.",
                        url,
                        type(exc).__name__,
                        exc,
                        attempt + 1,
                        retries + 1,
                        wait_s,
                    )
                    last_exc = exc
                    if attempt < retries:
                        self._sleep(wait_s)
                        continue
                    raise FetchError(f"Exhausted retries for {url}: {exc}") from exc
                except httpx.HTTPStatusError as exc:
                    logger.error("Non-retryable HTTP error on %s: %s", url, exc)
                    raise FetchError(f"HTTP error for {url}: {exc}") from exc

            raise FetchError(f"Failed to fetch {url}: {last_exc}")

        # Stdlib fallback when httpx is unavailable
        full_url = (
            f"{url}?{urllib.parse.urlencode(params)}"
            if params
            else url
        )
        hdrs = dict(self.config.headers)
        if extra_headers:
            hdrs.update(extra_headers)
        for attempt in range(retries + 1):
            try:
                req = urllib.request.Request(full_url, headers=hdrs)
                with urllib.request.urlopen(req, timeout=req_timeout) as resp:
                    return resp.read(), resp.headers.get("Content-Type", "")
            except urllib.error.HTTPError as exc:
                if exc.code in RETRYABLE_STATUS_CODES and attempt < retries:
                    wait_s = self._compute_backoff(attempt, exc.headers.get("Retry-After"))
                    logger.warning("HTTP %d from %s; backing off %.2fs", exc.code, full_url, wait_s)
                    self._sleep(wait_s)
                    continue
                raise FetchError(f"HTTP {exc.code} for {full_url}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt < retries:
                    wait_s = self._compute_backoff(attempt)
                    logger.warning("Timeout/URLError on %s; backing off %.2fs", full_url, wait_s)
                    self._sleep(wait_s)
                    continue
                raise FetchError(f"Network error for {full_url}: {exc}") from exc
        raise FetchError(f"Failed to fetch {full_url}")

    def get_text(
        self,
        url: str,
        params: dict[str, str] | None = None,
        timeout: float | None = None,
        extra_headers: dict[str, str] | None = None,
        force_encoding: str | None = None,
        max_retries: int | None = None,
    ) -> str:
        """Fetch decoded text from URL with session reuse, retry, and charset detection."""
        raw, content_type = self.get_raw(
            url,
            params=params,
            timeout=timeout,
            extra_headers=extra_headers,
            max_retries=max_retries,
        )
        return decode_response_bytes(raw, content_type=content_type, force_encoding=force_encoding)

    @staticmethod
    def cache_buster() -> dict[str, str]:
        return {"r": f"007{int(time.time() * 1000)}"}

    def fetch_live_matches_js(self) -> str:
        """Fetch live, finished, and upcoming matches JS payload (`bfdata_ut.js`) with CDN fallback."""
        try:
            return self.get_text(BFDATA_ENDPOINT, params=self.cache_buster())
        except FetchError:
            logger.warning("Primary bfdata CDN failed; falling back to %s", BFDATA_FALLBACK_ENDPOINT)
            return self.get_text(BFDATA_FALLBACK_ENDPOINT, params=self.cache_buster())

    def fetch_bookmaker_odds_xml(self, company_id: int) -> str:
        """Fetch multi-market (AH, 1X2, OU) XML payload for a specific bookmaker."""
        url = (
            CROWN_GOAL_XML_ENDPOINT
            if company_id == 3
            else GOAL_XML_TEMPLATE.format(company_id=company_id)
        )
        return self.get_text(url, params=self.cache_buster())

    def fetch_archive_html(self, yyyymmdd: str, kind: str = "over") -> str:
        """Fetch historical finished (`Over_YYYYMMDD.htm`) or future (`Next_YYYYMMDD.htm`) HTML."""
        template = ARCHIVE_OVER_TEMPLATE if kind.lower() == "over" else ARCHIVE_NEXT_TEMPLATE
        return self.get_text(template.format(yyyymmdd=yyyymmdd))
