from __future__ import annotations

from collections.abc import Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .raw_store import RawStore
from .session_types import session_kind
from .source import FetchAttempt, FetchResult, OpenF1Client


def is_official_grand_prix(meeting: Mapping[str, Any]) -> bool:
    """Exclude tests and cancelled calendar entries from the race workload."""
    if meeting.get("is_cancelled") is True:
        return False
    labels = " ".join(
        str(meeting.get(field, "")) for field in ("meeting_name", "meeting_official_name")
    ).lower()
    return "test" not in labels


def session_endpoint_names(session_type: str) -> tuple[str, ...]:
    """Return session-scoped endpoints, including the qualifying-owned grid."""
    names = ["laps", "stints", "weather", "session_result", "pit", "race_control"]
    normalized = session_type.strip().lower()
    if normalized in {"race", "sprint"}:
        names.extend(("position", "intervals", "overtakes"))
    if normalized in {"qualifying", "sprint qualifying", "sprint shootout"}:
        names.append("starting_grid")
    if normalized == "race":
        names.extend(("championship_drivers", "championship_teams"))
    return tuple(names)


@dataclass(frozen=True)
class RequestSpec:
    endpoint: str
    params: dict[str, Any]
    url: str | None = None
    archive_scope: tuple[int, int] | None = None


@dataclass(frozen=True)
class IngestionSummary:
    run_id: str
    requested: int
    successful: int
    failed: int
    records: int
    status: str
    errors: tuple[str, ...] = ()


@dataclass
class _RunState:
    requested: int = 0
    successful: int = 0
    failed: int = 0
    records: int = 0
    errors: list[str] = field(default_factory=list)


class IngestionPipeline:
    _PAYLOAD_REQUIRED_ENDPOINTS = {"meetings", "sessions", "drivers"}

    def __init__(self, client: OpenF1Client, store: RawStore, workers: int = 1):
        if workers < 1:
            raise ValueError("workers deve ser maior que zero")
        self.client = client
        self.store = store
        self.workers = workers

    def _cached_result(self, request: RequestSpec) -> FetchResult | None:
        cached = self.store.successful_response(
            request.endpoint,
            request.params,
            include_payload=request.endpoint in self._PAYLOAD_REQUIRED_ENDPOINTS,
        )
        if cached is None:
            return None
        payload = cached["payload"] if cached["payload"] is not None else []
        attempt = FetchAttempt(
            0,
            cached["fetched_at"],
            cached["latency_ms"],
            cached["http_status"],
            payload,
            None,
        )
        return FetchResult(request.endpoint, cached["request_url"], payload, (attempt,))

    def _persist_result(
        self, run_id, request: RequestSpec, result: FetchResult
    ) -> tuple[FetchResult, int]:
        final_response_id = None
        for attempt in result.attempts:
            response_id = self.store.record_response(
                run_id=run_id,
                endpoint=request.endpoint,
                request_url=result.url,
                request_params=request.params,
                attempt=attempt.attempt,
                http_status=attempt.status,
                fetched_at=attempt.started_at,
                latency_ms=attempt.elapsed_ms,
                payload=attempt.payload,
                error_message=attempt.error,
                archive_scope=request.archive_scope,
            )
            if attempt.payload is not None and attempt.status is not None and attempt.status < 400:
                final_response_id = response_id
        if result.successful and final_response_id is not None:
            if request.archive_scope is not None:
                return result, len(result.payload)
            return result, self.store.ingest_records(
                final_response_id, request.endpoint, result.payload
            )
        return result, 0

    def _execute(
        self,
        run_id,
        request: RequestSpec,
        resume: bool = False,
    ) -> tuple[FetchResult, int]:
        if resume:
            cached = self._cached_result(request)
            if cached is not None:
                return cached, 0
        result = self.client.fetch(request.endpoint, request.params, request.url)
        return self._persist_result(run_id, request, result)

    @staticmethod
    def _result_error(result: FetchResult) -> str:
        last = result.attempts[-1]
        return last.error or f"HTTP {last.status}"

    def _consume_result(
        self,
        request: RequestSpec,
        result: FetchResult,
        state: _RunState,
        count: int,
    ) -> Any | None:
        if result.successful:
            state.successful += 1
            state.records += count
            return result.payload
        if (
            request.endpoint in {"starting_grid", "circuit_info"}
            and result.attempts[-1].status == 404
        ):
            state.successful += 1
            return []
        state.failed += 1
        state.errors.append(f"{request.endpoint}: {self._result_error(result)}")
        return None

    def _execute_into(
        self,
        run_id,
        request: RequestSpec,
        state: _RunState,
        resume: bool = False,
    ) -> Any | None:
        state.requested += 1
        result, count = self._execute(run_id, request, resume=resume)
        return self._consume_result(request, result, state, count)

    def _failed_result(self, request: RequestSpec, error: Exception) -> FetchResult:
        url = request.url or self.client.build_url(
            self.client.base_url, request.endpoint, request.params
        )
        return FetchResult(
            request.endpoint,
            url,
            None,
            (FetchAttempt(1, datetime.now(UTC), 0, None, None, str(error)),),
        )

    def _execute_many(
        self,
        run_id,
        requests: Iterable[RequestSpec],
        state: _RunState,
        resume: bool = False,
    ) -> list[Any | None]:
        requests = list(requests)
        state.requested += len(requests)
        outcomes: list[Any | None] = [None] * len(requests)
        pending: dict[Future[FetchResult], tuple[int, RequestSpec]] = {}

        with ThreadPoolExecutor(max_workers=self.workers) as executor:
            for index, request in enumerate(requests):
                cached = self._cached_result(request) if resume else None
                if cached is not None:
                    outcomes[index] = self._consume_result(request, cached, state, 0)
                    continue
                pending[
                    executor.submit(
                        self.client.fetch, request.endpoint, request.params, request.url
                    )
                ] = (
                    index,
                    request,
                )

            for future in as_completed(pending):
                index, request = pending[future]
                try:
                    result = future.result()
                except Exception as error:  # pragma: no cover - defensive worker boundary
                    result = self._failed_result(request, error)
                result, count = self._persist_result(run_id, request, result)
                outcomes[index] = self._consume_result(request, result, state, count)
        return outcomes

    def _finish(self, run_id, state: _RunState) -> IngestionSummary:
        status = "completed" if not state.errors else "completed_with_errors"
        self.store.finish_run(
            run_id,
            status,
            state.requested,
            state.successful,
            state.failed,
            state.records,
            "; ".join(state.errors) or None,
        )
        return IngestionSummary(
            str(run_id),
            state.requested,
            state.successful,
            state.failed,
            state.records,
            status,
            tuple(state.errors),
        )

    def _ingest_meeting_into_run(
        self,
        run_id,
        meeting_key: int,
        state: _RunState,
        meeting: dict[str, Any] | None = None,
        fetch_meeting: bool = True,
        resume: bool = False,
    ) -> None:
        if fetch_meeting:
            payload = self._execute_into(
                run_id,
                RequestSpec("meetings", {"meeting_key": meeting_key}),
                state,
                resume=resume,
            )
            meeting = payload[0] if isinstance(payload, list) and payload else {}
        meeting = meeting or {}
        year = meeting.get("year")
        archive_scope = (int(year), meeting_key) if year is not None else None

        sessions_payload = self._execute_into(
            run_id,
            RequestSpec("sessions", {"meeting_key": meeting_key}),
            state,
            resume=resume,
        )
        sessions = sessions_payload if isinstance(sessions_payload, list) else []

        circuit_url = meeting.get("circuit_info_url")
        if circuit_url:
            self._execute_into(
                run_id,
                RequestSpec(
                    "circuit_info",
                    {"circuit_key": meeting.get("circuit_key"), "year": meeting.get("year")},
                    circuit_url,
                ),
                state,
                resume=resume,
            )

        for session in sessions:
            if not isinstance(session, dict) or session.get("session_key") is None:
                continue
            session_key = int(session["session_key"])
            session_type = session_kind(session)
            drivers_payload = self._execute_into(
                run_id,
                RequestSpec("drivers", {"session_key": session_key}),
                state,
                resume=resume,
            )
            self._execute_session_endpoints(run_id, session_key, session_type, state, resume=resume)
            drivers = drivers_payload if isinstance(drivers_payload, list) else []
            requests = []
            for driver in drivers:
                if not isinstance(driver, dict) or driver.get("driver_number") is None:
                    continue
                number = int(driver["driver_number"])
                requests.extend(
                    [
                        RequestSpec(
                            "car_data",
                            {"session_key": session_key, "driver_number": number},
                            archive_scope=archive_scope,
                        ),
                        RequestSpec(
                            "location",
                            {"session_key": session_key, "driver_number": number},
                            archive_scope=archive_scope,
                        ),
                    ]
                )
            self._execute_many(run_id, requests, state, resume=resume)

    def _execute_session_endpoints(
        self,
        run_id,
        session_key: int,
        session_type: str,
        state: _RunState,
        resume: bool = False,
    ) -> None:
        requests = [
            RequestSpec(endpoint, {"session_key": session_key})
            for endpoint in session_endpoint_names(session_type)
        ]
        self._execute_many(run_id, requests, state, resume=resume)

    def ingest_requests(
        self, requests: Iterable[RequestSpec], scope: Mapping[str, Any] | None = None
    ) -> IngestionSummary:
        requests = list(requests)
        run_id = self.store.start_run(dict(scope or {}))
        state = _RunState()
        for request in requests:
            self._execute_into(run_id, request, state)
        return self._finish(run_id, state)

    def ingest_meeting(self, meeting_key: int, resume: bool = False) -> IngestionSummary:
        """Discover and ingest every available endpoint for one meeting."""
        run_id = self.store.start_run({"meeting_key": meeting_key})
        state = _RunState()
        self._ingest_meeting_into_run(run_id, meeting_key, state, resume=resume)
        return self._finish(run_id, state)

    def ingest_season(self, year: int, resume: bool = False) -> IngestionSummary:
        """Discover and ingest all official meetings returned for a season."""
        run_id = self.store.start_run({"year": year})
        state = _RunState()
        meetings_payload = self._execute_into(
            run_id,
            RequestSpec("meetings", {"year": year}),
            state,
            resume=resume,
        )
        meetings = meetings_payload if isinstance(meetings_payload, list) else []
        meetings = [
            meeting
            for meeting in meetings
            if isinstance(meeting, dict)
            and meeting.get("meeting_key") is not None
            and is_official_grand_prix(meeting)
        ]
        for meeting in meetings:
            self._ingest_meeting_into_run(
                run_id,
                int(meeting["meeting_key"]),
                state,
                meeting=meeting,
                fetch_meeting=False,
                resume=resume,
            )
        return self._finish(run_id, state)
