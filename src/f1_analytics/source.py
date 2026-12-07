from __future__ import annotations

import gzip
import http.client
import json
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit


@dataclass(frozen=True)
class FetchAttempt:
    attempt: int
    started_at: datetime
    elapsed_ms: int
    status: int | None
    payload: Any | None
    error: str | None


@dataclass(frozen=True)
class FetchResult:
    endpoint: str
    url: str
    payload: Any | None
    attempts: tuple[FetchAttempt, ...]

    @property
    def successful(self) -> bool:
        return (
            self.payload is not None
            and self.attempts[-1].status is not None
            and self.attempts[-1].status < 400
        )


class RequestRateLimiter:
    """Process-local rolling-window limiter shared by concurrent workers."""

    def __init__(self, max_per_second: int = 3, max_per_minute: int = 30):
        if max_per_second < 1 or max_per_minute < 1:
            raise ValueError("Os limites de requisição devem ser maiores que zero")
        if max_per_second > max_per_minute:
            raise ValueError("O limite por segundo não pode exceder o limite por minuto")
        self.max_per_second = max_per_second
        self.max_per_minute = max_per_minute
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            wait = 0.0
            with self._lock:
                now = time.monotonic()
                while self._timestamps and self._timestamps[0] <= now - 60:
                    self._timestamps.popleft()

                if len(self._timestamps) >= self.max_per_minute:
                    wait = max(wait, self._timestamps[0] + 60 - now)
                recent = [timestamp for timestamp in self._timestamps if timestamp > now - 1]
                if len(recent) >= self.max_per_second:
                    wait = max(wait, recent[0] + 1 - now)
                if wait <= 0:
                    self._timestamps.append(now)
                    return
            time.sleep(max(wait, 0.01))


class OpenF1Error(RuntimeError):
    """Raised when OpenF1 cannot be reached after the configured retries."""


class OpenF1Client:
    def __init__(
        self,
        base_url: str = "https://api.openf1.org/v1",
        timeout: float = 30,
        retries: int = 2,
        backoff: float = 0.5,
        max_requests_per_second: int = 3,
        max_requests_per_minute: int = 30,
        rate_limiter: RequestRateLimiter | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self._thread = threading.local()
        self.rate_limiter = rate_limiter or RequestRateLimiter(
            max_requests_per_second, max_requests_per_minute
        )

    @staticmethod
    def build_url(base_url: str, endpoint: str, params: Mapping[str, Any] | None = None) -> str:
        params = params or {}
        # OpenF1 represents `field>=value` as an encoded `field>` key plus the query separator.
        query_params = {
            key[:-1] if key.endswith((">=", "<=")) else key: value for key, value in params.items()
        }
        query = urlencode(query_params)
        return f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}" + (f"?{query}" if query else "")

    def _request(self, url: str):
        for _ in range(6):
            target = urlsplit(url)
            classes = {"https": http.client.HTTPSConnection, "http": http.client.HTTPConnection}
            if target.scheme not in classes or target.hostname is None:
                raise ValueError("URL HTTP inválida.")
            host = (target.scheme, target.hostname, target.port)
            connection = getattr(self._thread, "connection", None)
            if host != getattr(self._thread, "host", None) or connection is None:
                if connection is not None:
                    connection.close()
                connection = classes[target.scheme](
                    target.hostname, target.port, timeout=self.timeout
                )
                self._thread.connection, self._thread.host = connection, host
            path = (target.path or "/") + ("?" + target.query if target.query else "")
            try:
                connection.request(
                    "GET",
                    path,
                    headers={
                        "User-Agent": "f1-analytics/0.1",
                        "Accept-Encoding": "gzip",
                    },
                )
                with connection.getresponse() as response:
                    body = response.read()
                    status, reason, headers = response.status, response.reason, response.headers
            except (OSError, http.client.HTTPException):
                connection.close()
                raise
            if status in {301, 302, 303, 307, 308} and headers.get("Location"):
                url = urljoin(url, headers["Location"])
                continue
            if headers.get("Content-Encoding", "").strip().lower() == "gzip":
                body = gzip.decompress(body)
            return status, reason, headers, body
        raise ValueError("Limite de redirecionamentos HTTP excedido.")

    def fetch(
        self,
        endpoint: str,
        params: Mapping[str, Any] | None = None,
        request_url: str | None = None,
    ) -> FetchResult:
        url = request_url or self.build_url(self.base_url, endpoint, params)
        attempts: list[FetchAttempt] = []

        for number in range(1, self.retries + 2):
            self.rate_limiter.acquire()
            started = datetime.now(UTC)
            clock = time.perf_counter()
            payload = None
            status = None
            error = None
            retry_after = 0.0
            try:
                status, reason, headers, body = self._request(url)
                if status < 400:
                    payload = json.loads(body)
                else:
                    error = f"HTTP {status}: {reason}"
                    if status == 429:
                        try:
                            retry_after = float(headers.get("Retry-After", 0))
                        except (TypeError, ValueError):
                            retry_after = 0.0
            except (OSError, ValueError, http.client.HTTPException) as exc:
                status = None
                error = str(exc)

            attempts.append(
                FetchAttempt(
                    attempt=number,
                    started_at=started,
                    elapsed_ms=round((time.perf_counter() - clock) * 1000),
                    status=status,
                    payload=payload if status is not None and status < 400 else None,
                    error=error,
                )
            )
            if status is not None and status < 400:
                return FetchResult(endpoint, url, payload, tuple(attempts))
            if number <= self.retries and (status is None or status == 429 or status >= 500):
                delay = self.backoff * (2 ** (number - 1))
                time.sleep(max(delay, retry_after))
                continue
            break

        return FetchResult(endpoint, url, None, tuple(attempts))
