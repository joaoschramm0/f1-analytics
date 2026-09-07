from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import pandas as pd
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb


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
        frame[target] = pd.to_datetime(frame[column], utc=True, errors="coerce")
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


def map_match_locations(
    locations: pd.DataFrame,
    maps: dict[int, tuple[pd.DataFrame, pd.DataFrame]],
    max_distance: float = 250.0,
    corner_window: float = 180.0,
) -> pd.DataFrame:
    if locations.empty:
        return locations.assign(
            track_position=pd.Series(dtype="float64"),
            distance_along_track=pd.Series(dtype="float64"),
            corner_number=pd.Series(dtype="Int64"),
            map_match_quality=pd.Series(dtype="string"),
        )
    output = locations.copy()
    output["track_position"] = pd.NA
    output["distance_along_track"] = pd.NA
    output["corner_number"] = pd.NA
    output["map_match_quality"] = "unmatched"
    output["distance_to_reference_m"] = pd.NA

    for meeting_key, indexes in output.groupby("meeting_key", dropna=False).groups.items():
        try:
            reference, corners = maps[int(meeting_key)]
        except (KeyError, TypeError, ValueError):
            continue
        if reference.empty:
            continue
        previous_s: float | None = None
        for index in indexes:
            row = output.loc[index]
            if pd.isna(row.get("x")) or pd.isna(row.get("y")):
                continue
            projection = project_point(float(row.x), float(row.y), reference)
            # Prefer continuous progress when two parts of a circuit are spatially close.
            if previous_s is not None:
                total = float(reference.distance_along_track.iloc[-1])
                candidates = [projection]
                if projection["s"] + total * 0.35 < previous_s:
                    shifted = dict(projection)
                    shifted["s"] += total
                    candidates.append(shifted)
                projection = min(candidates, key=lambda item: abs(item["s"] - previous_s))
                projection["s"] = projection["s"] % total if total else projection["s"]
            total = float(reference.distance_along_track.iloc[-1])
            previous_s = projection["s"]
            output.at[index, "distance_along_track"] = projection["s"]
            output.at[index, "track_position"] = projection["s"] / total if total else 0.0
            output.at[index, "distance_to_reference_m"] = projection["distance"]
            if projection["distance"] <= max_distance:
                output.at[index, "map_match_quality"] = "matched"
                if not corners.empty:
                    distances = (corners["distance_along_track"] - projection["s"]).abs()
                    nearest = distances.idxmin()
                    if float(distances.loc[nearest]) <= corner_window:
                        output.at[index, "corner_number"] = corners.loc[nearest, "corner_number"]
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
    if samples.empty:
        return samples.assign(lap_number=pd.Series(dtype="Int64"))
    result = samples.copy()
    result["lap_number"] = pd.NA
    if laps.empty:
        return result
    for values, indexes in result.groupby(
        ["session_key", "driver_number"], dropna=False
    ).groups.items():
        session_key, driver_number = values if isinstance(values, tuple) else (values,)
        candidates = laps[(laps.session_key == session_key) & (laps.driver_number == driver_number)]
        for index in indexes:
            timestamp = result.at[index, "recorded_at"]
            matches = candidates[
                (candidates.date_start <= timestamp)
                & (
                    candidates.date_start
                    + pd.to_timedelta(candidates.lap_duration.fillna(0), unit="s")
                    >= timestamp
                )
            ]
            if not matches.empty:
                result.at[index, "lap_number"] = matches.iloc[0].lap_number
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


@dataclass
class TreatmentResult:
    frames: dict[str, pd.DataFrame]
    map_by_meeting: dict[int, tuple[pd.DataFrame, pd.DataFrame]]


class PandasTreatment:
    def __init__(self, records_by_endpoint: dict[str, list[dict[str, Any]]]):
        self.records = records_by_endpoint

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
        grid = _normalize_simple(self.records.get("starting_grid", []), "starting_grid")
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

        maps, circuit_versions, track_points, track_corners = self._build_maps()
        locations = map_match_locations(locations, maps)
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

    def _build_maps(self):
        versions, points, corners, maps = [], [], [], {}
        for item in self.records.get("circuit_info", []):
            payload = item["payload"]
            circuit_key = int(payload.get("circuitKey") or payload.get("circuit_key"))
            year = int(payload["year"])
            reference = cumulative_reference(
                payload.get("x", []), payload.get("y", []), payload.get("trackPositionTime", [])
            )
            if reference.empty:
                continue
            corner_rows = []
            for corner in payload.get("corners", []):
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
                        "corner_number": int(corner["number"]),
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
                    "meeting_key": payload.get("meetingKey"),
                    "rotation": payload.get("rotation"),
                    "_raw_record_id": item["record_id"],
                }
            )
            point_rows = reference.assign(circuit_key=circuit_key, year=year)
            points.append(point_rows)
            corners.extend(corner_rows)
            meeting_key = (
                int(payload.get("meetingKey")) if payload.get("meetingKey") is not None else None
            )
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
                braking_events=("brake", lambda s: int((s.fillna(0) > 0).sum())),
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
                    braking_events=("brake", lambda s: int((s.fillna(0) > 0).sum())),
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


class TreatmentStore:
    def __init__(self, connection: psycopg.Connection):
        self.connection = connection

    def write(self, result: TreatmentResult) -> None:
        with self.connection.transaction():
            for name, (table, columns, keys) in FRAME_SPECS.items():
                frame = result.frames.get(name, pd.DataFrame())
                self._replace(table, columns, keys, frame)

    def _replace(
        self, table: str, columns: list[str], keys: list[str], frame: pd.DataFrame
    ) -> None:
        del keys  # Full rebuild makes the treated layer deterministic from RAW.
        with self.connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("TRUNCATE TABLE {} CASCADE").format(sql.Identifier(*table.split(".")))
            )
            if frame.empty:
                return
            db_columns = [
                "raw_record_id" if column == "_raw_record_id" else column for column in columns
            ]
            values = []
            for _, row in frame.iterrows():
                values.append(tuple(self._value(row.get(column)) for column in columns))
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(*table.split(".")),
                sql.SQL(", ").join(map(sql.Identifier, db_columns)),
                sql.SQL(", ").join(sql.Placeholder() for _ in db_columns),
            )
            cursor.executemany(query, values)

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
        return value
