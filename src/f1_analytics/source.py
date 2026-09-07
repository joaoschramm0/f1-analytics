from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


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


class OpenF1Error(RuntimeError):
    """Raised when OpenF1 cannot be reached after the configured retries."""


class OpenF1Client:
    def __init__(
        self,
        base_url: str = "https://api.openf1.org/v1",
        timeout: float = 30,
        retries: int = 2,
        backoff: float = 0.5,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff

    @staticmethod
    def build_url(base_url: str, endpoint: str, params: Mapping[str, Any] | None = None) -> str:
        params = params or {}
        # OpenF1 represents `field>=value` as an encoded `field>` key plus the query separator.
        query_params = {
            key[:-1] if key.endswith((">=", "<=")) else key: value for key, value in params.items()
        }
        query = urlencode(query_params)
        return f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}" + (f"?{query}" if query else "")

    def fetch(
        self,
        endpoint: str,
        params: Mapping[str, Any] | None = None,
        request_url: str | None = None,
    ) -> FetchResult:
        url = request_url or self.build_url(self.base_url, endpoint, params)
        attempts: list[FetchAttempt] = []

        for number in range(1, self.retries + 2):
            started = datetime.now(UTC)
            clock = time.perf_counter()
            payload = None
            status = None
            error = None
            try:
                request = Request(url, headers={"User-Agent": "f1-analytics/0.1"})
                with urlopen(request, timeout=self.timeout) as response:
                    status = response.status
                    payload = json.load(response)
            except HTTPError as exc:
                status = exc.code
                error = f"HTTP {exc.code}: {exc.reason}"
                try:
                    payload = json.loads(exc.read().decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    payload = None
            except (URLError, TimeoutError, OSError) as exc:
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
                time.sleep(self.backoff * (2 ** (number - 1)))
                continue
            break

        return FetchResult(endpoint, url, None, tuple(attempts))
