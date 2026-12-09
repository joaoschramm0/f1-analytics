from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from .live_metadata import refresh_live_metadata
from .session_types import session_kind, sprint_qualifiers


def _records(items: Iterable[dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for item in items:
        row = dict(item["payload"])
        row["_raw_record_id"] = item["record_id"]
        rows.append(row)
    return pd.json_normalize(rows) if rows else pd.DataFrame()


def _datetime(frame: pd.DataFrame, column: str, target: str | None = None) -> pd.DataFrame:
    target = target or column
    if column in frame:
        frame[target] = pd.to_datetime(frame[column], utc=True, errors="coerce", format="mixed")
    return frame


def _number(frame: pd.DataFrame, column: str, target: str | None = None) -> pd.DataFrame:
    target = target or column
    if column in frame:
        frame[target] = pd.to_numeric(frame[column], errors="coerce")
    return frame


def _column(frame: pd.DataFrame, column: str, default: Any = None) -> pd.Series:
    return frame[column] if column in frame else pd.Series(default, index=frame.index)


def parse_gap(value: Any) -> float | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        text = str(value).strip()
        if not text or "LAP" in text.upper():
            return None
        return float(text)
    except ValueError:
        return None


def project_point(x: float, y: float, reference: pd.DataFrame) -> dict[str, float]:
    """Project a point onto the closest polyline segment."""
    best = {"distance": float("inf"), "s": 0.0, "x": x, "y": y}
    for index in range(len(reference) - 1):
        ax, ay = float(reference.iloc[index].x), float(reference.iloc[index].y)
        bx, by = float(reference.iloc[index + 1].x), float(reference.iloc[index + 1].y)
        dx, dy = bx - ax, by - ay
        length_squared = dx * dx + dy * dy
        t = 0.0 if length_squared == 0 else ((x - ax) * dx + (y - ay) * dy) / length_squared
        t = max(0.0, min(1.0, t))
        px, py = ax + t * dx, ay + t * dy
        distance = ((x - px) ** 2 + (y - py) ** 2) ** 0.5
        if distance < best["distance"]:
            segment_length = float(reference.iloc[index + 1].distance_along_track) - float(
                reference.iloc[index].distance_along_track
            )
            best = {
                "distance": distance,
                "s": float(reference.iloc[index].distance_along_track) + t * segment_length,
                "x": px,
                "y": py,
            }
    return best


def cumulative_reference(
    x_values: list[Any], y_values: list[Any], times: list[Any]
) -> pd.DataFrame:
    rows = []
    distance = 0.0
    for index, (x, y) in enumerate(zip(x_values, y_values, strict=True)):
        if index:
            distance += (
                (float(x) - float(x_values[index - 1])) ** 2
                + (float(y) - float(y_values[index - 1])) ** 2
            ) ** 0.5
        rows.append(
            {
                "point_index": index,
                "x": float(x),
                "y": float(y),
                "source_track_position_time": float(times[index])
                if index < len(times) and times[index] is not None
                else None,
                "distance_along_track": distance,
            }
        )
    result = pd.DataFrame(rows)
    if not result.empty and distance:
        result["track_position"] = result["distance_along_track"] / distance
    else:
        result["track_position"] = 0.0
    return result


def _project_arrays(
    points: np.ndarray, starts: np.ndarray, ends: np.ndarray, start_s: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Project many points onto a small candidate set of polyline segments."""
    vectors = ends - starts
    lengths_squared = np.einsum("ij,ij->i", vectors, vectors)
    lengths_squared[lengths_squared == 0] = 1.0
    relative = points[:, None, :] - starts[None, :, :]
    factors = np.einsum("nsi,si->ns", relative, vectors) / lengths_squared
    np.clip(factors, 0.0, 1.0, out=factors)
    projected = starts[None, :, :] + factors[:, :, None] * vectors[None, :, :]
    squared = np.sum((points[:, None, :] - projected) ** 2, axis=2)
    nearest = np.argmin(squared, axis=1)
    rows = np.arange(len(points))
    segment_lengths = np.sqrt(lengths_squared)
    return start_s[nearest] + factors[rows, nearest] * segment_lengths[nearest], np.sqrt(
        squared[rows, nearest]
    )


def _project_with_spatial_grid(
    points: np.ndarray, reference: pd.DataFrame, max_distance: float, branch_gap: float
) -> tuple[np.ndarray, np.ndarray]:
    """Keep the nearest projection on each distinct branch of a spatial cell."""
    vertices = reference[["x", "y"]].to_numpy(dtype=float)
    starts, ends = vertices[:-1], vertices[1:]
    start_s = reference["distance_along_track"].to_numpy(dtype=float)[:-1]
    cell_size = max(max_distance, 1.0)
    grid: dict[tuple[int, int], list[int]] = {}
    for segment, (start, end) in enumerate(zip(starts, ends, strict=True)):
        low = np.floor((np.minimum(start, end) - max_distance) / cell_size).astype(int)
        high = np.floor((np.maximum(start, end) + max_distance) / cell_size).astype(int)
        for cell_x in range(low[0], high[0] + 1):
            for cell_y in range(low[1], high[1] + 1):
                grid.setdefault((cell_x, cell_y), []).append(segment)

    cells, inverse = np.unique(
        np.floor(points / cell_size).astype(int), axis=0, return_inverse=True
    )
    groups = []
    for cell in cells:
        candidates = np.asarray(grid.get(tuple(cell), []), dtype=int)
        split = np.flatnonzero(np.diff(start_s[candidates]) > branch_gap) + 1
        groups.append(np.split(candidates, split) if candidates.size else [])

    width = max(1, *(len(group) for group in groups))
    positions = np.full((len(points), width), np.nan)
    distances = np.full((len(points), width), np.inf)
    unresolved = []
    for cell_index, branches in enumerate(groups):
        row_indexes = np.flatnonzero(inverse == cell_index)
        if not branches:
            unresolved.append(row_indexes)
            continue
        for offset in range(0, len(row_indexes), 10_000):
            indexes = row_indexes[offset : offset + 10_000]
            for branch, candidates in enumerate(branches):
                positions[indexes, branch], distances[indexes, branch] = _project_arrays(
                    points[indexes], starts[candidates], ends[candidates], start_s[candidates]
                )

    # A repeated off-track coordinate only needs one (diagnostic) nearest-distance calculation.
    if unresolved:
        indexes = np.concatenate(unresolved)
        unique, lookup = np.unique(points[indexes], axis=0, return_inverse=True)
        best_s = np.empty(len(unique))
        best_distance = np.empty(len(unique))
        for offset in range(0, len(unique), 10_000):
            batch = slice(offset, offset + 10_000)
            best_s[batch], best_distance[batch] = _project_arrays(
                unique[batch], starts, ends, start_s
            )
        positions[indexes, 0] = best_s[lookup]
        distances[indexes, 0] = best_distance[lookup]
    rank = distances.argsort(axis=1, kind="stable")
    return np.take_along_axis(positions, rank, axis=1), np.take_along_axis(distances, rank, axis=1)


def _track_delta(position: float, previous: float, loop_length: float | None) -> float:
    delta = position - previous
    if loop_length:
        return (delta + loop_length / 2) % loop_length - loop_length / 2
    return delta


def _follow_track(
    positions: np.ndarray,
    distances: np.ndarray,
    times: np.ndarray,
    ordered: np.ndarray,
    loop_length: float | None,
    max_distance: float,
    units_per_meter: float,
    selected: np.ndarray,
) -> None:
    previous_time = None
    previous_s = velocity = 0.0
    rejected_start = rejected_time = None
    rejected_s = 0.0

    for index in ordered:
        if distances[index, 0] > max_distance:
            rejected_start = rejected_time = None
            continue
        time = int(times[index])
        closest_s = positions[index, 0]
        if previous_time is None or time - previous_time > 5_000_000_000:
            selected[index] = 0
            previous_time, previous_s, velocity = time, closest_s, 0.0
            rejected_start = rejected_time = None
            continue

        dt = (time - previous_time) / 1_000_000_000
        max_forward = max(250.0, 135.0 * dt)
        expected = velocity * dt
        best = None
        for branch, (position, distance) in enumerate(
            zip(positions[index], distances[index], strict=True)
        ):
            if distance > max_distance:
                break
            delta = _track_delta(position, previous_s, loop_length) / units_per_meter
            if -80.0 <= delta <= max_forward:
                score = (delta < -50.0, abs(delta - expected), distance)
                if best is None or score < best[0]:
                    best = (score, branch, delta)

        if best is not None:
            _, branch, delta = best
            selected[index] = branch
            if dt > 0:
                velocity = max(0.0, min(135.0, delta / dt))
                previous_time, previous_s = time, positions[index, branch]
            rejected_start = rejected_time = None
            continue

        if rejected_time is None:
            rejected_start = time
        else:
            step = (time - rejected_time) / 1_000_000_000
            delta = _track_delta(closest_s, rejected_s, loop_length) / units_per_meter
            if not (0 < step <= 2.5 and -50.0 <= delta <= max(250.0, 135.0 * step)):
                rejected_start = time
        rejected_time, rejected_s = time, closest_s
        if time - rejected_start >= 4_000_000_000:
            selected[index] = 0
            previous_time, previous_s, velocity = time, closest_s, 0.0
            rejected_start = rejected_time = None


def _select_track_projections(
    samples: pd.DataFrame,
    positions: np.ndarray,
    distances: np.ndarray,
    loop_length: float | None,
    max_distance: float,
    units_per_meter: float,
) -> np.ndarray:
    selected = np.where(distances[:, 0] <= max_distance, 0, -1)
    if "recorded_at" not in samples:
        return selected
    times = pd.to_datetime(samples["recorded_at"], utc=True, errors="coerce", format="mixed")
    time_ns = times.to_numpy(dtype="datetime64[ns]").view("int64")
    keys = [key for key in ("session_key", "driver_number") if key in samples]
    groups = (
        samples.groupby(keys, dropna=False, sort=False).indices.values()
        if keys
        else (np.arange(len(samples)),)
    )
    timed = times.notna().to_numpy()
    for indices in groups:
        indices = indices[timed[indices]]
        ordered = indices[np.argsort(time_ns[indices], kind="stable")]
        selected[ordered] = -1
        _follow_track(
            positions,
            distances,
            time_ns,
            ordered,
            loop_length,
            max_distance,
            units_per_meter,
            selected,
        )
    return selected


def map_match_locations(
    locations: pd.DataFrame,
    maps: dict[int, tuple[pd.DataFrame, pd.DataFrame]],
    max_distance: float = 250.0,
    corner_window: float = 180.0,
    *,
    units_per_meter: float = 1.0,
) -> pd.DataFrame:
    if locations.empty:
        return locations.assign(
            track_position=pd.Series(dtype="float64"),
            distance_along_track=pd.Series(dtype="float64"),
            corner_number=pd.Series(dtype="Int64"),
            map_match_quality=pd.Series(dtype="string"),
        )
    output = locations.copy()
    output["track_position"] = np.nan
    output["distance_along_track"] = np.nan
    output["corner_number"] = pd.Series(pd.NA, index=output.index, dtype="Int64")
    output["map_match_quality"] = "unmatched"
    output["distance_to_reference_m"] = np.nan

    for meeting_key, indexes in output.groupby("meeting_key", dropna=False).groups.items():
        try:
            reference, corners = maps[int(meeting_key)]
        except (KeyError, TypeError, ValueError):
            continue
        samples = output.loc[indexes]
        xy = samples[["x", "y"]].to_numpy(dtype=float)
        valid = np.isfinite(xy).all(axis=1)
        if len(reference) < 2 or not valid.any():
            continue
        samples = samples.loc[valid]
        positions, distances = _project_with_spatial_grid(
            xy[valid],
            reference,
            max_distance,
            300.0 * units_per_meter,
        )
        total = float(reference.distance_along_track.iloc[-1])
        endpoints = reference[["x", "y"]].iloc[[0, -1]].to_numpy(dtype=float)
        loop_length = total if np.linalg.norm(endpoints[0] - endpoints[1]) <= max_distance else None
        selected = _select_track_projections(
            samples,
            positions,
            distances,
            loop_length,
            max_distance,
            units_per_meter,
        )
        matched = selected >= 0
        output.loc[samples.index, "distance_to_reference_m"] = distances[
            np.arange(len(samples)), np.maximum(0, selected)
        ]
        matched_indexes = samples.index[matched]
        matched_s = positions[matched, selected[matched]]
        output.loc[matched_indexes, "distance_along_track"] = matched_s
        output.loc[matched_indexes, "track_position"] = matched_s / total if total else 0.0
        output.loc[matched_indexes, "map_match_quality"] = "matched"
        if not corners.empty and matched.any():
            corner_s = corners["distance_along_track"].to_numpy(dtype=float)
            corner_numbers = corners["corner_number"].to_numpy(dtype=int)
            for start in range(0, len(matched_s), 100_000):
                values = matched_s[start : start + 100_000]
                delta = np.abs(values[:, None] - corner_s[None, :])
                if total:
                    delta = np.minimum(delta, total - delta)
                nearest = np.argmin(delta, axis=1)
                close = delta[np.arange(len(values)), nearest] <= corner_window
                target = matched_indexes[start : start + 100_000][close]
                output.loc[target, "corner_number"] = corner_numbers[nearest[close]]
    return output


def join_car_and_location(
    car: pd.DataFrame, locations: pd.DataFrame, tolerance: str = "500ms"
) -> pd.DataFrame:
    if car.empty:
        return car.copy()
    if locations.empty:
        result = car.copy()
        for column in (
            "x",
            "y",
            "z",
            "track_position",
            "distance_along_track",
            "corner_number",
            "map_match_quality",
        ):
            result[column] = pd.NA
        result["join_quality"] = "unmatched"
        return result

    keys = ["session_key", "driver_number"]
    groups = []
    for values, left in car.groupby(keys, dropna=False):
        values = values if isinstance(values, tuple) else (values,)
        right = locations
        for key, value in zip(keys, values, strict=True):
            right = right[right[key] == value]
        left = left.sort_values("recorded_at").copy()
        right = right.sort_values("recorded_at").copy()
        if right.empty:
            left["join_quality"] = "unmatched"
            for column in (
                "x",
                "y",
                "z",
                "track_position",
                "distance_along_track",
                "corner_number",
                "map_match_quality",
            ):
                left[column] = pd.NA
        else:
            right = right[
                [
                    "recorded_at",
                    "x",
                    "y",
                    "z",
                    "track_position",
                    "distance_along_track",
                    "corner_number",
                    "map_match_quality",
                ]
            ]
            left = pd.merge_asof(
                left,
                right,
                on="recorded_at",
                direction="nearest",
                tolerance=pd.Timedelta(tolerance),
            )
            left["join_quality"] = left["x"].notna().map({True: "matched", False: "unmatched"})
        groups.append(left)
    return pd.concat(groups, ignore_index=True) if groups else car.copy()


def assign_laps(samples: pd.DataFrame, laps: pd.DataFrame) -> pd.DataFrame:
    if samples.empty or laps.empty:
        return samples.assign(lap_number=pd.Series(pd.NA, index=samples.index, dtype="Int64"))
    groups = []
    for values, left in samples.groupby(["session_key", "driver_number"], dropna=False):
        session_key, driver_number = values if isinstance(values, tuple) else (values,)
        left = left.sort_values("recorded_at").copy()
        candidates = laps[
            (laps.session_key == session_key)
            & (laps.driver_number == driver_number)
            & laps.date_start.notna()
        ].sort_values("date_start")
        if candidates.empty:
            left["lap_number"] = pd.NA
        else:
            intervals = candidates[["date_start", "lap_number", "lap_duration"]].copy()
            duration_end = intervals.date_start + pd.to_timedelta(intervals.lap_duration, unit="s")
            intervals["lap_end"] = intervals.date_start.shift(-1).fillna(duration_end)
            left = pd.merge_asof(
                left,
                intervals[["date_start", "lap_number", "lap_end"]],
                left_on="recorded_at",
                right_on="date_start",
                direction="backward",
            )
            outside = left.lap_end.notna() & (left.recorded_at > left.lap_end)
            left.loc[outside, "lap_number"] = pd.NA
            left.drop(columns=["date_start", "lap_end"], inplace=True)
        groups.append(left)
    result = pd.concat(groups, ignore_index=True) if groups else samples.copy()
    result["lap_number"] = result["lap_number"].astype("Int64")
    return result


def _normalize_simple(items: list[dict[str, Any]], endpoint: str) -> pd.DataFrame:
    frame = _records(items)
    if frame.empty:
        return frame
    if endpoint in {
        "car_data",
        "location",
        "position",
        "intervals",
        "weather",
        "pit",
        "race_control",
        "overtakes",
        "team_radio",
    }:
        _datetime(frame, "date", "recorded_at")
    if endpoint == "laps":
        _datetime(frame, "date_start")
    return frame


def _circuit_map_key(item: dict) -> tuple[int, int | None] | None:
    payload = item["payload"]
    if not isinstance(payload, dict):
        return None
    year = (item.get("request_params") or {}).get("year") or payload.get("year")
    try:
        x, y = (np.asarray(payload.get(axis, []), dtype=float) for axis in ("x", "y"))
        if x.ndim != 1 or y.ndim != 1:
            return None
        coordinates = np.column_stack((x, y))
        if len(coordinates) < 2 or not np.isfinite(coordinates).all():
            return None
        if not np.any(np.diff(coordinates, axis=0)):
            return None
        return int(payload.get("circuitKey") or payload["circuit_key"]), int(year) if year else None
    except (KeyError, TypeError, ValueError):
        return None


def has_circuit_map(records: Iterable[dict], meeting: dict) -> bool:
    circuit, year = int(meeting["circuit_key"]), int(meeting["year"])
    return any(_circuit_map_key(item) in {(circuit, year), (circuit, None)} for item in records)


def circuit_session_order(session: dict) -> tuple[int, int]:
    priority = {"qualifying": 0, "race": 1, "practice": 2}
    return priority.get(session_kind(session), 3), int(session["session_key"])


def _resample_circuit(seconds: np.ndarray, xy: np.ndarray, duration: float) -> np.ndarray | None:
    inside = (seconds >= 0) & (seconds <= duration)
    covered = seconds[inside]
    if len(covered) < 30 or np.diff(np.r_[0, covered, duration]).max() > 1.5:
        return None
    if covered[0] > 0.75 or duration - covered[-1] > 0.75:
        return None

    times = np.r_[0, covered[(covered > 0) & (covered < duration)], duration]
    trace = np.column_stack([np.interp(times, seconds, axis) for axis in xy.T])
    steps = np.linalg.norm(np.diff(trace, axis=0), axis=1)
    # OpenF1 GPS coordinates are in decimeters.
    if np.linalg.norm(trace[-1] - trace[0]) > 600 or np.any(steps > 1350 * np.diff(times) + 100):
        return None
    trace[-1] = trace[0]
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(trace, axis=0), axis=1))]
    keep = np.r_[True, np.diff(distance) > 0]
    length = distance[-1]
    if not 15_000 <= length <= 100_000:
        return None
    stations = np.linspace(0, length, int(np.ceil(length / 100)), endpoint=False)
    points = np.column_stack([np.interp(stations, distance[keep], axis[keep]) for axis in trace.T])
    smooth = (np.roll(points, 1, axis=0) + 2 * points + np.roll(points, -1, axis=0)) / 4
    smooth[0] = trace[0]
    return np.vstack((smooth, smooth[0]))


def _circuit_corners(points: np.ndarray) -> list[dict]:
    loop = points[:-1]
    approach = loop - np.roll(loop, 3, axis=0)
    departure = np.roll(loop, -3, axis=0) - loop
    cross = approach[:, 0] * departure[:, 1] - approach[:, 1] * departure[:, 0]
    angles = np.arctan2(np.abs(cross), np.sum(approach * departure, axis=1))
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    peaks = np.flatnonzero(
        (angles >= np.deg2rad(18)) & (angles > np.roll(angles, 1)) & (angles >= np.roll(angles, -1))
    )
    selected: list[int] = []
    for index in sorted(peaks, key=lambda i: (-angles[i], i)):
        gaps = np.abs(distance[index] - distance[selected])
        if np.all(np.minimum(gaps, distance[-1] - gaps) >= 650):
            selected.append(index)
    return [
        {
            "number": number,
            "trackPosition": {"x": float(loop[index, 0]), "y": float(loop[index, 1])},
            "length": float(distance[index]),
        }
        for number, index in enumerate(sorted(selected), start=1)
    ]


def synthesize_circuit_map(
    meeting: dict, laps: pd.DataFrame, locations: pd.DataFrame
) -> dict | None:
    """Build a deterministic reference from a fast, fully covered lap in one session."""
    if not {"date_start", "lap_duration", "driver_number"} <= set(laps) or not {
        "recorded_at",
        "x",
        "y",
        "driver_number",
    } <= set(locations):
        return None
    laps = laps.assign(lap_duration=pd.to_numeric(laps.lap_duration, errors="coerce"))
    valid = laps[
        laps.date_start.notna()
        & np.isfinite(laps.lap_duration)
        & (laps.lap_duration > 0)
        & ~_column(laps, "is_pit_out_lap", False).isin([True])
    ]
    if valid.empty:
        return None
    fast = valid[valid.lap_duration <= 1.07 * valid.lap_duration.min()]
    gps = locations.assign(
        x=pd.to_numeric(locations.x, errors="coerce"), y=pd.to_numeric(locations.y, errors="coerce")
    )
    gps = gps[gps.recorded_at.notna() & np.isfinite(gps.x) & np.isfinite(gps.y)]
    drivers = {
        driver: samples.sort_values("recorded_at", kind="stable").drop_duplicates("recorded_at")
        for driver, samples in gps.groupby("driver_number", sort=False)
    }
    for lap in fast.sort_values(["lap_duration", "date_start", "driver_number"]).itertuples():
        samples = drivers.get(lap.driver_number)
        if samples is None:
            continue
        seconds = (samples.recorded_at - lap.date_start).dt.total_seconds().to_numpy()
        nearby = (seconds >= -0.75) & (seconds <= lap.lap_duration + 0.75)
        points = _resample_circuit(
            seconds[nearby], samples.loc[nearby, ["x", "y"]].to_numpy(), lap.lap_duration
        )
        if points is not None:
            return {
                "record_id": None,
                "payload": {
                    "circuitKey": int(meeting["circuit_key"]),
                    "year": int(meeting["year"]),
                    "meetingKey": int(meeting["meeting_key"]),
                    "circuitName": meeting.get("circuit_short_name"),
                    "x": points[:, 0].tolist(),
                    "y": points[:, 1].tolist(),
                    "corners": _circuit_corners(points),
                },
            }
    return None


def circuit_map_from_records(meeting: dict, records: dict[str, list[dict]]) -> dict | None:
    return synthesize_circuit_map(
        meeting,
        _normalize_simple(records.get("laps", []), "laps"),
        _normalize_simple(records.get("location", []), "location"),
    )


@dataclass
class TreatmentResult:
    frames: dict[str, pd.DataFrame]
    map_by_meeting: dict[int, tuple[pd.DataFrame, pd.DataFrame]]


class PandasTreatment:
    def __init__(self, records_by_endpoint: dict[str, list[dict[str, Any]]]):
        self.records = records_by_endpoint

    def _starting_grid(self) -> pd.DataFrame:
        records = self.records.get("starting_grid", [])
        sessions = self.records.get("sessions", [])
        context = self.records.get("session_context", sessions)
        session_keys = {item["payload"].get("session_key") for item in sessions}
        qualifiers = sprint_qualifiers(item["payload"] for item in context)
        observed = {
            (item["payload"].get("session_key"), item["payload"].get("driver_number"))
            for item in records
        }
        source = [*records, *self.records.get("sprint_grid_source", [])]
        copied = []
        for sprint, qualifier in qualifiers.items():
            if sprint not in session_keys:
                continue
            for item in source:
                payload = item["payload"]
                key = (sprint, payload.get("driver_number"))
                if payload.get("session_key") == qualifier and key not in observed:
                    copied.append({**item, "payload": {**payload, "session_key": sprint}})
                    observed.add(key)
        return _normalize_simple([*records, *copied], "starting_grid")

    def build(self) -> TreatmentResult:
        meetings = _normalize_simple(self.records.get("meetings", []), "meetings")
        sessions = _normalize_simple(self.records.get("sessions", []), "sessions")
        drivers = _normalize_simple(self.records.get("drivers", []), "drivers")
        laps = _normalize_simple(self.records.get("laps", []), "laps")
        car = _normalize_simple(self.records.get("car_data", []), "car_data")
        locations = _normalize_simple(self.records.get("location", []), "location")
        stints = _normalize_simple(self.records.get("stints", []), "stints")
        weather = _normalize_simple(self.records.get("weather", []), "weather")
        results = _normalize_simple(self.records.get("session_result", []), "session_result")
        championship_drivers = _normalize_simple(
            self.records.get("championship_drivers", []), "championship_drivers"
        )
        championship_teams = _normalize_simple(
            self.records.get("championship_teams", []), "championship_teams"
        )
        grid = self._starting_grid()
        positions = _normalize_simple(self.records.get("position", []), "position")
        intervals = _normalize_simple(self.records.get("intervals", []), "intervals")
        pit = _normalize_simple(self.records.get("pit", []), "pit")
        race_control = _normalize_simple(self.records.get("race_control", []), "race_control")
        overtakes = _normalize_simple(self.records.get("overtakes", []), "overtakes")

        for frame, numeric_columns in [
            (
                laps,
                [
                    "meeting_key",
                    "session_key",
                    "driver_number",
                    "lap_number",
                    "duration_sector_1",
                    "duration_sector_2",
                    "duration_sector_3",
                    "i1_speed",
                    "i2_speed",
                    "lap_duration",
                    "st_speed",
                ],
            ),
            (
                car,
                [
                    "meeting_key",
                    "session_key",
                    "driver_number",
                    "n_gear",
                    "speed",
                    "drs",
                    "throttle",
                    "brake",
                    "rpm",
                ],
            ),
            (locations, ["meeting_key", "session_key", "driver_number", "x", "y", "z"]),
            (
                stints,
                [
                    "meeting_key",
                    "session_key",
                    "stint_number",
                    "driver_number",
                    "lap_start",
                    "lap_end",
                    "tyre_age_at_start",
                ],
            ),
        ]:
            for column in numeric_columns:
                _number(frame, column)

        for frame in (car, locations, positions, intervals, weather, pit, race_control, overtakes):
            for column in (
                "meeting_key",
                "session_key",
                "driver_number",
                "lap_number",
                "position",
                "stint_number",
                "x",
                "y",
                "z",
                "speed",
                "throttle",
                "brake",
                "rpm",
                "n_gear",
                "drs",
                "stop_duration",
                "lane_duration",
                "interval",
                "gap_to_leader",
                "wind_direction",
                "qualifying_phase",
                "sector",
            ):
                _number(frame, column)
        for frame in (sessions, meetings, drivers, grid):
            for column in (
                "meeting_key",
                "session_key",
                "driver_number",
                "position",
                "number_of_laps",
                "lap_duration",
            ):
                _number(frame, column)
        for frame in (results, championship_drivers, championship_teams):
            for column in (
                "meeting_key",
                "session_key",
                "driver_number",
                "position",
                "position_start",
                "position_current",
                "points_start",
                "points_current",
            ):
                _number(frame, column)

        maps, circuit_versions, track_points, track_corners = self._build_maps(
            meetings, sessions, laps, locations
        )
        # OpenF1 locations and the circuit traces use tenths of a meter.
        locations = map_match_locations(locations, maps, units_per_meter=10.0)
        joined = join_car_and_location(car, locations)
        joined = assign_laps(joined, laps)
        joined["gear"] = joined["n_gear"] if "n_gear" in joined else pd.NA
        telemetry = self._telemetry_frame(joined)
        laps = self._laps_frame(laps)
        session_results = self._session_results(results)
        qualifying_results = self._qualifying_results(results)
        lap_metrics = self._lap_metrics(laps, joined, stints)
        summary = self._session_summary(laps, joined, sessions, session_results)

        return TreatmentResult(
            {
                "meetings": self._select(
                    meetings,
                    [
                        "meeting_key",
                        "year",
                        "meeting_name",
                        "meeting_official_name",
                        "location",
                        "country_key",
                        "country_code",
                        "country_name",
                        "circuit_key",
                        "circuit_short_name",
                        "circuit_type",
                        "circuit_info_url",
                        "gmt_offset",
                        "date_start",
                        "date_end",
                        "is_cancelled",
                        "_raw_record_id",
                    ],
                ),
                "sessions": self._select(
                    sessions,
                    [
                        "session_key",
                        "meeting_key",
                        "session_type",
                        "session_name",
                        "date_start",
                        "date_end",
                        "circuit_key",
                        "circuit_short_name",
                        "country_name",
                        "location",
                        "year",
                        "is_cancelled",
                        "_raw_record_id",
                    ],
                ),
                "driver_entries": self._select(
                    drivers,
                    [
                        "session_key",
                        "driver_number",
                        "meeting_key",
                        "full_name",
                        "name_acronym",
                        "broadcast_name",
                        "first_name",
                        "last_name",
                        "team_name",
                        "team_colour",
                        "country_code",
                        "headshot_url",
                        "_raw_record_id",
                    ],
                ),
                "circuit_versions": circuit_versions,
                "track_reference_points": track_points,
                "track_corners": track_corners,
                "laps": laps,
                "car_telemetry": self._select(
                    car,
                    [
                        "session_key",
                        "driver_number",
                        "recorded_at",
                        "meeting_key",
                        "n_gear",
                        "speed",
                        "drs",
                        "throttle",
                        "brake",
                        "rpm",
                        "_raw_record_id",
                    ],
                ),
                "location_samples": self._select(
                    locations,
                    [
                        "session_key",
                        "driver_number",
                        "recorded_at",
                        "meeting_key",
                        "x",
                        "y",
                        "z",
                        "_raw_record_id",
                    ],
                ),
                "stints": self._select(
                    stints,
                    [
                        "session_key",
                        "driver_number",
                        "stint_number",
                        "meeting_key",
                        "lap_start",
                        "lap_end",
                        "compound",
                        "tyre_age_at_start",
                        "_raw_record_id",
                    ],
                ),
                "weather": self._select(
                    weather,
                    [
                        "session_key",
                        "recorded_at",
                        "meeting_key",
                        "air_temperature",
                        "track_temperature",
                        "humidity",
                        "pressure",
                        "rainfall",
                        "wind_direction",
                        "wind_speed",
                        "_raw_record_id",
                    ],
                ),
                "session_results": session_results,
                "qualifying_results": qualifying_results,
                "championship_driver_snapshots": self._select(
                    championship_drivers,
                    [
                        "session_key",
                        "driver_number",
                        "meeting_key",
                        "position_start",
                        "position_current",
                        "points_start",
                        "points_current",
                        "_raw_record_id",
                    ],
                ),
                "championship_team_snapshots": self._select(
                    championship_teams,
                    [
                        "session_key",
                        "team_name",
                        "meeting_key",
                        "position_start",
                        "position_current",
                        "points_start",
                        "points_current",
                        "_raw_record_id",
                    ],
                ),
                "starting_grid": self._select(
                    grid,
                    [
                        "session_key",
                        "driver_number",
                        "meeting_key",
                        "position",
                        "lap_duration",
                        "_raw_record_id",
                    ],
                ),
                "position_samples": self._select(
                    positions,
                    [
                        "session_key",
                        "driver_number",
                        "recorded_at",
                        "meeting_key",
                        "position",
                        "_raw_record_id",
                    ],
                ),
                "interval_samples": self._intervals(intervals),
                "pit_stops": self._select(
                    pit,
                    [
                        "session_key",
                        "driver_number",
                        "meeting_key",
                        "recorded_at",
                        "lap_number",
                        "lane_duration",
                        "stop_duration",
                        "_raw_record_id",
                    ],
                ),
                "race_control_events": self._select(
                    race_control,
                    [
                        "session_key",
                        "driver_number",
                        "meeting_key",
                        "recorded_at",
                        "lap_number",
                        "category",
                        "flag",
                        "scope",
                        "sector",
                        "qualifying_phase",
                        "message",
                        "_raw_record_id",
                    ],
                ),
                "overtakes": self._select(
                    overtakes,
                    [
                        "session_key",
                        "meeting_key",
                        "recorded_at",
                        "overtaking_driver_number",
                        "overtaken_driver_number",
                        "position",
                        "_raw_record_id",
                    ],
                ),
                "driver_session_summary": summary,
                "driver_lap_metrics": lap_metrics,
                "driver_track_metrics": telemetry,
            },
            maps,
        )

    def _select(self, frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
        result = frame.copy()
        for column in columns:
            if column not in result:
                result[column] = pd.NA
        return result[columns]

    def _build_maps(self, meetings: pd.DataFrame, sessions, laps, locations):
        versions, points, corners, maps = [], [], [], {}
        circuit_records = list(self.records.get("circuit_info", []))
        if "session_key" in laps and "session_key" in locations:
            for meeting in meetings.to_dict("records"):
                if pd.isna(meeting.get("circuit_key")) or pd.isna(meeting.get("year")):
                    continue
                if has_circuit_map(circuit_records, meeting):
                    continue
                candidates = (
                    session
                    for session in sessions.to_dict("records")
                    if session.get("meeting_key") == meeting["meeting_key"]
                    and pd.notna(session.get("session_key"))
                )
                for session in sorted(candidates, key=circuit_session_order):
                    key = session["session_key"]
                    synthetic = synthesize_circuit_map(
                        meeting,
                        laps[laps.session_key == key],
                        locations[locations.session_key == key],
                    )
                    if synthetic is not None:
                        circuit_records.append(synthetic)
                        break
        for item in circuit_records:
            map_key = _circuit_map_key(item)
            if map_key is None:
                continue
            circuit_key, requested_year = map_key
            payload = item["payload"]
            synthetic_meeting = payload.get("meetingKey") if item["record_id"] is None else None
            targets: list[tuple[int, int | None]] = []
            if not meetings.empty and "circuit_key" in meetings:
                matching = meetings[meetings.circuit_key == circuit_key]
                targets = [
                    (int(row.year), int(row.meeting_key))
                    for row in matching.itertuples()
                    if pd.notna(row.year)
                    and pd.notna(row.meeting_key)
                    and requested_year in {None, int(row.year)}
                    and synthetic_meeting in {None, int(row.meeting_key)}
                ]
                if not targets:
                    continue
            if not targets:
                if requested_year is None:
                    continue
                year = requested_year
                meeting = payload.get("meetingKey")
                targets = [(year, int(meeting) if meeting is not None else None)]
            reference = cumulative_reference(
                payload["x"], payload["y"], payload.get("trackPositionTime") or []
            )
            if reference.empty:
                continue
            # The catalog and telemetry identify turns by integer number.
            # Keep the primary turn when the feed also supplies a lettered variant.
            corners_by_number = {}
            for corner in payload.get("corners") or []:
                number = int(corner["number"])
                previous = corners_by_number.get(number)
                if previous is None or (previous.get("letter") and not corner.get("letter")):
                    corners_by_number[number] = corner
            for year, meeting_key in targets:
                corner_rows = []
                for number, corner in corners_by_number.items():
                    projected = project_point(
                        float(corner["trackPosition"]["x"]),
                        float(corner["trackPosition"]["y"]),
                        reference,
                    )
                    total = float(reference.distance_along_track.iloc[-1])
                    corner_rows.append(
                        {
                            "circuit_key": circuit_key,
                            "year": year,
                            "corner_number": number,
                            "x": float(corner["trackPosition"]["x"]),
                            "y": float(corner["trackPosition"]["y"]),
                            "source_track_length": float(corner["length"]),
                            "track_position": projected["s"] / total if total else 0.0,
                            "distance_along_track": projected["s"],
                        }
                    )
                versions.append(
                    {
                        "circuit_key": circuit_key,
                        "year": year,
                        "circuit_name": payload.get("circuitName"),
                        "meeting_key": meeting_key,
                        "rotation": payload.get("rotation"),
                        "_raw_record_id": item["record_id"],
                    }
                )
                points.append(reference.assign(circuit_key=circuit_key, year=year))
                corners.extend(corner_rows)
                if meeting_key is not None:
                    maps[meeting_key] = (reference, pd.DataFrame(corner_rows))
        return (
            maps,
            pd.DataFrame(versions),
            pd.concat(points, ignore_index=True) if points else pd.DataFrame(),
            pd.DataFrame(corners),
        )

    def _laps_frame(self, laps: pd.DataFrame) -> pd.DataFrame:
        return self._select(
            laps,
            [
                "session_key",
                "driver_number",
                "lap_number",
                "meeting_key",
                "date_start",
                "duration_sector_1",
                "duration_sector_2",
                "duration_sector_3",
                "i1_speed",
                "i2_speed",
                "is_pit_out_lap",
                "lap_duration",
                "segments_sector_1",
                "segments_sector_2",
                "segments_sector_3",
                "st_speed",
                "_raw_record_id",
            ],
        )

    def _telemetry_frame(self, joined: pd.DataFrame) -> pd.DataFrame:
        result = self._select(
            joined,
            [
                "session_key",
                "driver_number",
                "recorded_at",
                "lap_number",
                "track_position",
                "distance_along_track",
                "corner_number",
                "x",
                "y",
                "z",
                "speed",
                "throttle",
                "brake",
                "rpm",
                "gear",
                "drs",
                "map_match_quality",
                "join_quality",
                "_raw_record_id",
            ],
        )
        result["raw_metric_version"] = "0.1.0"
        return result

    def _lap_metrics(
        self, laps: pd.DataFrame, telemetry: pd.DataFrame, stints: pd.DataFrame
    ) -> pd.DataFrame:
        if laps.empty:
            return pd.DataFrame()
        result = laps[["session_key", "driver_number", "lap_number", "lap_duration"]].copy()
        for column in ("duration_sector_1", "duration_sector_2", "duration_sector_3"):
            values = laps.groupby("session_key")[column].transform("min")
            result[f"sector_{column[-1]}_delta_s"] = laps[column] - values
        if telemetry.empty:
            aggregates = pd.DataFrame(
                index=result.set_index(["session_key", "driver_number", "lap_number"]).index
            )
        else:
            aggregates = telemetry.groupby(
                ["session_key", "driver_number", "lap_number"], dropna=False
            ).agg(
                speed_max=("speed", "max"),
                average_speed=("speed", "mean"),
                throttle_percentage=("throttle", "mean"),
                braking_events=("brake", self._count_braking_events),
            )
        result = (
            result.set_index(["session_key", "driver_number", "lap_number"])
            .join(aggregates)
            .reset_index()
        )
        if not stints.empty:
            stint_rows = []
            for _, stint in stints.iterrows():
                stint_rows.append(stint)
            for column in ("compound", "tyre_age_at_start"):
                result[column] = pd.NA
            for index, row in result.iterrows():
                match = stints[
                    (stints.session_key == row.session_key)
                    & (stints.driver_number == row.driver_number)
                    & (stints.lap_start <= row.lap_number)
                    & (stints.lap_end >= row.lap_number)
                ]
                if not match.empty:
                    result.at[index, "compound"] = match.iloc[0].get("compound")
                    result.at[index, "tyre_age_at_start"] = match.iloc[0].get("tyre_age_at_start")
        else:
            result["compound"] = pd.NA
            result["tyre_age_at_start"] = pd.NA
        result["metric_quality"] = result.apply(
            lambda row: "observed" if pd.notna(row.get("speed_max")) else "lap_only", axis=1
        )
        result["raw_metric_version"] = "0.1.0"
        return self._select(
            result,
            [
                "session_key",
                "driver_number",
                "lap_number",
                "lap_duration",
                "sector_1_delta_s",
                "sector_2_delta_s",
                "sector_3_delta_s",
                "speed_max",
                "average_speed",
                "throttle_percentage",
                "braking_events",
                "compound",
                "tyre_age_at_start",
                "metric_quality",
                "raw_metric_version",
            ],
        )

    @staticmethod
    def _count_braking_events(series: pd.Series) -> int:
        active = series.fillna(0).gt(0)
        return int((active & ~active.shift(fill_value=False)).sum())

    def _session_summary(
        self,
        laps: pd.DataFrame,
        telemetry: pd.DataFrame,
        sessions: pd.DataFrame,
        results: pd.DataFrame,
    ) -> pd.DataFrame:
        if laps.empty:
            return pd.DataFrame()
        grouped = laps.groupby(["session_key", "driver_number"], dropna=False)
        summary = grouped.agg(
            lap_count=("lap_number", "count"),
            best_lap_s=("lap_duration", "min"),
            best_sector_1_s=("duration_sector_1", "min"),
            best_sector_2_s=("duration_sector_2", "min"),
            best_sector_3_s=("duration_sector_3", "min"),
            speed_trap_max=("st_speed", "max"),
        ).reset_index()
        if not telemetry.empty:
            speed = (
                telemetry.groupby(["session_key", "driver_number"], dropna=False)
                .agg(
                    speed_max=("speed", "max"),
                    average_speed=("speed", "mean"),
                    throttle_percentage=("throttle", "mean"),
                    braking_events=("brake", self._count_braking_events),
                )
                .reset_index()
            )
            summary = summary.merge(speed, on=["session_key", "driver_number"], how="left")
        summary = summary.merge(
            self._select(sessions, ["session_key", "meeting_key", "session_type", "session_name"]),
            on="session_key",
            how="left",
        )
        if not results.empty:
            summary = summary.merge(
                self._select(
                    results, ["session_key", "driver_number", "position", "gap_to_leader_s"]
                ),
                on=["session_key", "driver_number"],
                how="left",
            )
            summary.rename(
                columns={"position": "result_position", "gap_to_leader_s": "result_gap_s"},
                inplace=True,
            )
        summary["raw_metric_version"] = "0.1.0"
        return self._select(
            summary,
            [
                "session_key",
                "driver_number",
                "meeting_key",
                "session_type",
                "session_name",
                "lap_count",
                "best_lap_s",
                "best_sector_1_s",
                "best_sector_2_s",
                "best_sector_3_s",
                "speed_max",
                "speed_trap_max",
                "average_speed",
                "throttle_percentage",
                "braking_events",
                "result_position",
                "result_gap_s",
                "raw_metric_version",
            ],
        )

    def _session_results(self, results: pd.DataFrame) -> pd.DataFrame:
        if results.empty:
            return pd.DataFrame()
        frame = results.copy()
        frame["result_time_s"] = (
            frame["duration"].where(
                frame["duration"].map(lambda value: not isinstance(value, list)), pd.NA
            )
            if "duration" in frame
            else pd.NA
        )
        frame["result_time_kind"] = "unknown"
        frame["gap_to_leader_raw"] = frame.get(
            "gap_to_leader", pd.Series(pd.NA, index=frame.index)
        ).map(lambda value: None if isinstance(value, list) else value)
        frame["gap_to_leader_s"] = frame["gap_to_leader_raw"].map(parse_gap)
        return self._select(
            frame,
            [
                "session_key",
                "driver_number",
                "meeting_key",
                "position",
                "number_of_laps",
                "dnf",
                "dns",
                "dsq",
                "result_time_s",
                "result_time_kind",
                "gap_to_leader_raw",
                "gap_to_leader_s",
                "_raw_record_id",
            ],
        )

    def _qualifying_results(self, results: pd.DataFrame) -> pd.DataFrame:
        rows = []
        for _, row in results.iterrows():
            duration = row.get("duration")
            gap = row.get("gap_to_leader")
            if not isinstance(duration, list) and not isinstance(gap, list):
                continue
            for index, phase in enumerate(("Q1", "Q2", "Q3")):
                duration_value = (
                    duration[index]
                    if isinstance(duration, list) and index < len(duration)
                    else None
                )
                gap_value = gap[index] if isinstance(gap, list) and index < len(gap) else None
                rows.append(
                    {
                        "session_key": row.get("session_key"),
                        "driver_number": row.get("driver_number"),
                        "phase": phase,
                        "duration_s": parse_gap(duration_value),
                        "gap_to_leader_raw": gap_value,
                        "gap_to_leader_s": parse_gap(gap_value),
                        "_raw_record_id": row.get("_raw_record_id"),
                    }
                )
        return pd.DataFrame(rows)

    def _intervals(self, frame: pd.DataFrame) -> pd.DataFrame:
        result = self._select(
            frame,
            [
                "session_key",
                "driver_number",
                "recorded_at",
                "meeting_key",
                "interval",
                "gap_to_leader",
                "_raw_record_id",
            ],
        )
        if result.empty:
            return result
        result.rename(
            columns={"interval": "interval_raw", "gap_to_leader": "gap_to_leader_raw"}, inplace=True
        )
        result["interval_s"] = result["interval_raw"].map(parse_gap)
        result["gap_to_leader_s"] = result["gap_to_leader_raw"].map(parse_gap)
        return result


FRAME_SPECS: dict[str, tuple[str, list[str], list[str]]] = {
    "meetings": (
        "core.meetings",
        [
            "meeting_key",
            "year",
            "meeting_name",
            "meeting_official_name",
            "location",
            "country_key",
            "country_code",
            "country_name",
            "circuit_key",
            "circuit_short_name",
            "circuit_type",
            "circuit_info_url",
            "gmt_offset",
            "date_start",
            "date_end",
            "is_cancelled",
            "_raw_record_id",
        ],
        ["meeting_key"],
    ),
    "sessions": (
        "core.sessions",
        [
            "session_key",
            "meeting_key",
            "session_type",
            "session_name",
            "date_start",
            "date_end",
            "circuit_key",
            "circuit_short_name",
            "country_name",
            "location",
            "year",
            "is_cancelled",
            "_raw_record_id",
        ],
        ["session_key"],
    ),
    "driver_entries": (
        "core.driver_entries",
        [
            "session_key",
            "driver_number",
            "meeting_key",
            "full_name",
            "name_acronym",
            "broadcast_name",
            "first_name",
            "last_name",
            "team_name",
            "team_colour",
            "country_code",
            "headshot_url",
            "_raw_record_id",
        ],
        ["session_key", "driver_number"],
    ),
    "circuit_versions": (
        "core.circuit_versions",
        ["circuit_key", "year", "circuit_name", "meeting_key", "rotation", "_raw_record_id"],
        ["circuit_key", "year"],
    ),
    "track_reference_points": (
        "core.track_reference_points",
        [
            "circuit_key",
            "year",
            "point_index",
            "x",
            "y",
            "source_track_position_time",
            "distance_along_track",
            "track_position",
        ],
        ["circuit_key", "year", "point_index"],
    ),
    "track_corners": (
        "core.track_corners",
        ["circuit_key", "year", "corner_number", "x", "y", "source_track_length", "track_position"],
        ["circuit_key", "year", "corner_number"],
    ),
    "laps": (
        "core.laps",
        [
            "session_key",
            "driver_number",
            "lap_number",
            "meeting_key",
            "date_start",
            "duration_sector_1",
            "duration_sector_2",
            "duration_sector_3",
            "i1_speed",
            "i2_speed",
            "is_pit_out_lap",
            "lap_duration",
            "segments_sector_1",
            "segments_sector_2",
            "segments_sector_3",
            "st_speed",
            "_raw_record_id",
        ],
        ["session_key", "driver_number", "lap_number"],
    ),
    "car_telemetry": (
        "core.car_telemetry",
        [
            "session_key",
            "driver_number",
            "recorded_at",
            "meeting_key",
            "n_gear",
            "speed",
            "drs",
            "throttle",
            "brake",
            "rpm",
            "_raw_record_id",
        ],
        ["session_key", "driver_number", "recorded_at"],
    ),
    "location_samples": (
        "core.location_samples",
        [
            "session_key",
            "driver_number",
            "recorded_at",
            "meeting_key",
            "x",
            "y",
            "z",
            "_raw_record_id",
        ],
        ["session_key", "driver_number", "recorded_at"],
    ),
    "stints": (
        "core.stints",
        [
            "session_key",
            "driver_number",
            "stint_number",
            "meeting_key",
            "lap_start",
            "lap_end",
            "compound",
            "tyre_age_at_start",
            "_raw_record_id",
        ],
        ["session_key", "driver_number", "stint_number"],
    ),
    "weather": (
        "core.weather",
        [
            "session_key",
            "recorded_at",
            "meeting_key",
            "air_temperature",
            "track_temperature",
            "humidity",
            "pressure",
            "rainfall",
            "wind_direction",
            "wind_speed",
            "_raw_record_id",
        ],
        ["session_key", "recorded_at"],
    ),
    "session_results": (
        "core.session_results",
        [
            "session_key",
            "driver_number",
            "meeting_key",
            "position",
            "number_of_laps",
            "dnf",
            "dns",
            "dsq",
            "result_time_s",
            "result_time_kind",
            "gap_to_leader_raw",
            "gap_to_leader_s",
            "_raw_record_id",
        ],
        ["session_key", "driver_number"],
    ),
    "qualifying_results": (
        "core.qualifying_results",
        [
            "session_key",
            "driver_number",
            "phase",
            "duration_s",
            "gap_to_leader_raw",
            "gap_to_leader_s",
            "_raw_record_id",
        ],
        ["session_key", "driver_number", "phase"],
    ),
    "championship_driver_snapshots": (
        "core.championship_driver_snapshots",
        [
            "session_key",
            "driver_number",
            "meeting_key",
            "position_start",
            "position_current",
            "points_start",
            "points_current",
            "_raw_record_id",
        ],
        ["session_key", "driver_number"],
    ),
    "championship_team_snapshots": (
        "core.championship_team_snapshots",
        [
            "session_key",
            "team_name",
            "meeting_key",
            "position_start",
            "position_current",
            "points_start",
            "points_current",
            "_raw_record_id",
        ],
        ["session_key", "team_name"],
    ),
    "starting_grid": (
        "core.starting_grid",
        [
            "session_key",
            "driver_number",
            "meeting_key",
            "position",
            "lap_duration",
            "_raw_record_id",
        ],
        ["session_key", "driver_number"],
    ),
    "position_samples": (
        "core.position_samples",
        [
            "session_key",
            "driver_number",
            "recorded_at",
            "meeting_key",
            "position",
            "_raw_record_id",
        ],
        ["session_key", "driver_number", "recorded_at"],
    ),
    "interval_samples": (
        "core.interval_samples",
        [
            "session_key",
            "driver_number",
            "recorded_at",
            "meeting_key",
            "interval_raw",
            "interval_s",
            "gap_to_leader_raw",
            "gap_to_leader_s",
            "_raw_record_id",
        ],
        ["session_key", "driver_number", "recorded_at"],
    ),
    "pit_stops": (
        "core.pit_stops",
        [
            "session_key",
            "driver_number",
            "meeting_key",
            "recorded_at",
            "lap_number",
            "lane_duration",
            "stop_duration",
            "_raw_record_id",
        ],
        ["_raw_record_id"],
    ),
    "race_control_events": (
        "core.race_control_events",
        [
            "session_key",
            "driver_number",
            "meeting_key",
            "recorded_at",
            "lap_number",
            "category",
            "flag",
            "scope",
            "sector",
            "qualifying_phase",
            "message",
            "_raw_record_id",
        ],
        ["_raw_record_id"],
    ),
    "overtakes": (
        "core.overtakes",
        [
            "session_key",
            "meeting_key",
            "recorded_at",
            "overtaking_driver_number",
            "overtaken_driver_number",
            "position",
            "_raw_record_id",
        ],
        ["_raw_record_id"],
    ),
    "driver_session_summary": (
        "mart.driver_session_summary",
        [
            "session_key",
            "driver_number",
            "meeting_key",
            "session_type",
            "session_name",
            "lap_count",
            "best_lap_s",
            "best_sector_1_s",
            "best_sector_2_s",
            "best_sector_3_s",
            "speed_max",
            "speed_trap_max",
            "average_speed",
            "throttle_percentage",
            "braking_events",
            "result_position",
            "result_gap_s",
            "raw_metric_version",
        ],
        ["session_key", "driver_number"],
    ),
    "driver_lap_metrics": (
        "mart.driver_lap_metrics",
        [
            "session_key",
            "driver_number",
            "lap_number",
            "lap_duration",
            "sector_1_delta_s",
            "sector_2_delta_s",
            "sector_3_delta_s",
            "speed_max",
            "average_speed",
            "throttle_percentage",
            "braking_events",
            "compound",
            "tyre_age_at_start",
            "metric_quality",
            "raw_metric_version",
        ],
        ["session_key", "driver_number", "lap_number"],
    ),
    "driver_track_metrics": (
        "mart.driver_track_metrics",
        [
            "session_key",
            "driver_number",
            "recorded_at",
            "lap_number",
            "track_position",
            "distance_along_track",
            "corner_number",
            "x",
            "y",
            "z",
            "speed",
            "throttle",
            "brake",
            "rpm",
            "gear",
            "drs",
            "map_match_quality",
            "join_quality",
            "raw_metric_version",
        ],
        ["session_key", "driver_number", "recorded_at"],
    ),
}


TABLE_SCOPE_COLUMNS: dict[str, str] = {
    "core.meetings": "meeting_key",
    "core.sessions": "session_key",
    "core.driver_entries": "session_key",
    "core.laps": "session_key",
    "core.car_telemetry": "session_key",
    "core.location_samples": "session_key",
    "core.stints": "session_key",
    "core.weather": "session_key",
    "core.session_results": "session_key",
    "core.qualifying_results": "session_key",
    "core.championship_driver_snapshots": "session_key",
    "core.championship_team_snapshots": "session_key",
    "core.starting_grid": "session_key",
    "core.position_samples": "session_key",
    "core.interval_samples": "session_key",
    "core.pit_stops": "session_key",
    "core.race_control_events": "session_key",
    "core.overtakes": "session_key",
    "mart.driver_session_summary": "session_key",
    "mart.driver_lap_metrics": "session_key",
    "mart.driver_track_metrics": "session_key",
}


class TreatmentStore:
    def __init__(self, connection: psycopg.Connection):
        self.connection = connection

    def write(
        self,
        result: TreatmentResult,
        scope: Mapping[str, Any] | None = None,
    ) -> None:
        try:
            with self.connection.transaction():
                for name, (table, columns, keys) in FRAME_SPECS.items():
                    frame = result.frames.get(name, pd.DataFrame())
                    if scope is None:
                        self._replace(table, columns, keys, frame)
                    else:
                        self._replace_scoped(table, columns, frame, scope)
                with self.connection.cursor() as cursor:
                    if scope is None:
                        cursor.execute("""
                            DELETE FROM mart.session_live_bounds AS b
                            WHERE NOT EXISTS (
                                SELECT 1 FROM core.sessions AS s WHERE s.session_key = b.session_key
                            )
                        """)
                        cursor.execute("SELECT session_key FROM core.sessions ORDER BY session_key")
                        session_keys = [key for (key,) in cursor.fetchall()]
                    else:
                        session_keys = sorted(scope.get("session_keys", []))
                    for key in session_keys:
                        refresh_live_metadata(cursor, key, invalidate_export=True)
            # Pandas treatment often follows a SELECT on the same psycopg connection.
            # Commit the outer transaction as well as the transaction context.
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def _replace(
        self, table: str, columns: list[str], keys: list[str], frame: pd.DataFrame
    ) -> None:
        del keys  # Full rebuild is deterministic when no scope is provided.
        with self.connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("TRUNCATE TABLE {} CASCADE").format(sql.Identifier(*table.split(".")))
            )
            self._insert(cursor, table, columns, frame)

    def _replace_scoped(
        self,
        table: str,
        columns: list[str],
        frame: pd.DataFrame,
        scope: Mapping[str, Any],
    ) -> None:
        with self.connection.cursor() as cursor:
            self._delete_scope(cursor, table, scope)
            self._insert(cursor, table, columns, frame)

    def _delete_scope(self, cursor, table: str, scope: Mapping[str, Any]) -> None:
        if table in {"core.circuit_versions", "core.track_reference_points", "core.track_corners"}:
            pairs = list(scope.get("circuit_years", []))
            if not pairs:
                return
            placeholders = sql.SQL(", ").join(sql.SQL("(%s, %s)") for _ in pairs)
            cursor.execute(
                sql.SQL("DELETE FROM {} WHERE (circuit_key, year) IN ({})").format(
                    sql.Identifier(*table.split(".")), placeholders
                ),
                [value for pair in pairs for value in pair],
            )
            return

        column = TABLE_SCOPE_COLUMNS.get(table)
        if column == "meeting_key":
            values = list(scope.get("meeting_keys", []))
        elif column == "session_key":
            values = list(scope.get("session_keys", []))
        else:
            return
        if not values:
            return
        cursor.execute(
            sql.SQL("DELETE FROM {} WHERE {} = ANY(%s)").format(
                sql.Identifier(*table.split(".")), sql.Identifier(column)
            ),
            (values,),
        )

    def _insert(self, cursor, table: str, columns: list[str], frame: pd.DataFrame) -> None:
        if frame.empty:
            return
        db_columns = [
            "raw_record_id" if column == "_raw_record_id" else column for column in columns
        ]
        query = sql.SQL("COPY {} ({}) FROM STDIN").format(
            sql.Identifier(*table.split(".")),
            sql.SQL(", ").join(map(sql.Identifier, db_columns)),
        )
        with cursor.copy(query) as copy:
            for row in frame[columns].itertuples(index=False, name=None):
                copy.write_row(tuple(self._value(value) for value in row))

    @staticmethod
    def _value(value: Any) -> Any:
        if (
            value is None
            or value is pd.NA
            or value is pd.NaT
            or (isinstance(value, float) and pd.isna(value))
        ):
            return None
        if isinstance(value, pd.Timestamp):
            return value.to_pydatetime()
        if isinstance(value, (list, dict)):
            return Jsonb(value)
        if hasattr(value, "item"):
            value = value.item()
        # COPY uses PostgreSQL's text input format and integer columns reject
        # Pandas' nullable-number representation such as ``1.0``.
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
