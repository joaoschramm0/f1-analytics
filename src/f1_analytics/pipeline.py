from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .raw_store import RawStore
from .source import FetchResult, OpenF1Client


@dataclass(frozen=True)
class RequestSpec:
    endpoint: str
    params: dict[str, Any]
    url: str | None = None


@dataclass(frozen=True)
class IngestionSummary:
    run_id: str
    requested: int
    successful: int
    failed: int
    records: int


class IngestionPipeline:
    def __init__(self, client: OpenF1Client, store: RawStore):
        self.client = client
        self.store = store

    def _execute(self, run_id, request: RequestSpec) -> tuple[FetchResult, int]:
        result = self.client.fetch(request.endpoint, request.params, request.url)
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
            )
            if attempt.payload is not None and attempt.status is not None and attempt.status < 400:
                final_response_id = response_id
        if result.successful and final_response_id is not None:
            return result, self.store.ingest_records(
                final_response_id, request.endpoint, result.payload
            )
        return result, 0

    @staticmethod
    def _result_error(result: FetchResult) -> str:
        last = result.attempts[-1]
        return last.error or f"HTTP {last.status}"

    def ingest_requests(
        self, requests: Iterable[RequestSpec], scope: Mapping[str, Any] | None = None
    ) -> IngestionSummary:
        requests = list(requests)
        run_id = self.store.start_run(dict(scope or {}))
        successful = failed = records = 0
        errors: list[str] = []
        for request in requests:
            result, count = self._execute(run_id, request)
            if result.successful:
                successful += 1
                records += count
            else:
                failed += 1
                errors.append(f"{request.endpoint}: {self._result_error(result)}")
        status = "completed" if not errors else "completed_with_errors"
        self.store.finish_run(
            run_id, status, len(requests), successful, failed, records, "; ".join(errors) or None
        )
        return IngestionSummary(str(run_id), len(requests), successful, failed, records)

    def ingest_meeting(self, meeting_key: int) -> IngestionSummary:
        """Discover and ingest a complete meeting while recording every request in one run."""
        run_id = self.store.start_run({"meeting_key": meeting_key})
        requested = successful = failed = records = 0
        errors: list[str] = []

        def execute(request: RequestSpec) -> Any | None:
            nonlocal requested, successful, failed, records
            requested += 1
            result, count = self._execute(run_id, request)
            if result.successful:
                successful += 1
                records += count
                return result.payload
            failed += 1
            errors.append(f"{request.endpoint}: {self._result_error(result)}")
            return None

        meetings = execute(RequestSpec("meetings", {"meeting_key": meeting_key}))
        meeting = meetings[0] if isinstance(meetings, list) and meetings else {}
        sessions = execute(RequestSpec("sessions", {"meeting_key": meeting_key}))
        sessions = sessions if isinstance(sessions, list) else []

        circuit_url = meeting.get("circuit_info_url") if isinstance(meeting, dict) else None
        if circuit_url:
            execute(
                RequestSpec(
                    "circuit_info",
                    {"circuit_key": meeting.get("circuit_key"), "year": meeting.get("year")},
                    circuit_url,
                )
            )

        for session in sessions:
            if not isinstance(session, dict) or session.get("session_key") is None:
                continue
            session_key = session["session_key"]
            session_type = str(session.get("session_type", "")).lower()
            drivers = execute(RequestSpec("drivers", {"session_key": session_key}))
            execute(RequestSpec("laps", {"session_key": session_key}))
            execute(RequestSpec("stints", {"session_key": session_key}))
            execute(RequestSpec("weather", {"session_key": session_key}))
            execute(RequestSpec("session_result", {"session_key": session_key}))
            execute(RequestSpec("pit", {"session_key": session_key}))
            execute(RequestSpec("race_control", {"session_key": session_key}))
            if session_type == "race":
                execute(RequestSpec("starting_grid", {"session_key": session_key}))
                execute(RequestSpec("position", {"session_key": session_key}))
                execute(RequestSpec("intervals", {"session_key": session_key}))
                execute(RequestSpec("overtakes", {"session_key": session_key}))
                execute(RequestSpec("championship_drivers", {"session_key": session_key}))
                execute(RequestSpec("championship_teams", {"session_key": session_key}))
            for driver in drivers if isinstance(drivers, list) else []:
                if isinstance(driver, dict) and driver.get("driver_number") is not None:
                    number = driver["driver_number"]
                    execute(
                        RequestSpec(
                            "car_data", {"session_key": session_key, "driver_number": number}
                        )
                    )
                    execute(
                        RequestSpec(
                            "location", {"session_key": session_key, "driver_number": number}
                        )
                    )

        status = "completed" if not errors else "completed_with_errors"
        self.store.finish_run(
            run_id, status, requested, successful, failed, records, "; ".join(errors) or None
        )
        return IngestionSummary(str(run_id), requested, successful, failed, records)
