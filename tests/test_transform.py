import pandas as pd

from f1_analytics.transform import (
    PandasTreatment,
    assign_laps,
    join_car_and_location,
    map_match_locations,
    parse_gap,
)


def test_parse_gap_handles_laps_and_numbers():
    assert parse_gap(0.125) == 0.125
    assert parse_gap("0.250") == 0.25
    assert parse_gap("+1 LAP") is None
    assert parse_gap(None) is None


def test_map_matching_projects_points_and_marks_quality():
    reference = pd.DataFrame(
        {
            "x": [0.0, 100.0, 100.0],
            "y": [0.0, 0.0, 100.0],
            "distance_along_track": [0.0, 100.0, 200.0],
        }
    )
    corners = pd.DataFrame({"corner_number": [1], "distance_along_track": [100.0]})
    locations = pd.DataFrame(
        [
            {
                "meeting_key": 1,
                "session_key": 10,
                "driver_number": 12,
                "recorded_at": pd.Timestamp("2025-01-01", tz="UTC"),
                "x": 50,
                "y": 2,
                "z": 0,
            },
            {
                "meeting_key": 1,
                "session_key": 10,
                "driver_number": 12,
                "recorded_at": pd.Timestamp("2025-01-01 00:00:01", tz="UTC"),
                "x": 100,
                "y": 50,
                "z": 0,
            },
        ]
    )

    result = map_match_locations(
        locations, {1: (reference, corners)}, max_distance=10, corner_window=60
    )

    assert result["map_match_quality"].tolist() == ["matched", "matched"]
    assert result["track_position"].tolist() == [0.25, 0.75]
    assert result["corner_number"].tolist() == [1, 1]


def test_temporal_join_and_lap_assignment_respect_tolerances():
    car = pd.DataFrame(
        [
            {
                "session_key": 10,
                "driver_number": 12,
                "recorded_at": pd.Timestamp("2025-01-01T12:00:01.200Z"),
                "speed": 200,
            }
        ]
    )
    location = pd.DataFrame(
        [
            {
                "session_key": 10,
                "driver_number": 12,
                "recorded_at": pd.Timestamp("2025-01-01T12:00:01Z"),
                "x": 1,
                "y": 2,
                "z": 3,
                "track_position": 0.5,
                "distance_along_track": 50,
                "corner_number": 1,
                "map_match_quality": "matched",
            }
        ]
    )
    laps = pd.DataFrame(
        [
            {
                "session_key": 10,
                "driver_number": 12,
                "lap_number": 1,
                "date_start": pd.Timestamp("2025-01-01T12:00:00Z"),
                "lap_duration": 90.0,
            }
        ]
    )

    joined = join_car_and_location(car, location)
    assigned = assign_laps(joined, laps)

    assert assigned.loc[0, "join_quality"] == "matched"
    assert assigned.loc[0, "track_position"] == 0.5
    assert assigned.loc[0, "lap_number"] == 1


def test_treatment_normalizes_qualifying_arrays_and_builds_metrics():
    records = {
        "meetings": [
            {
                "record_id": 1,
                "payload": {
                    "meeting_key": 1,
                    "year": 2025,
                    "meeting_name": "Test GP",
                    "circuit_key": 7,
                },
            }
        ],
        "sessions": [
            {
                "record_id": 2,
                "payload": {
                    "session_key": 10,
                    "meeting_key": 1,
                    "session_type": "Qualifying",
                    "session_name": "Qualifying",
                },
            }
        ],
        "drivers": [
            {
                "record_id": 3,
                "payload": {
                    "session_key": 10,
                    "meeting_key": 1,
                    "driver_number": 12,
                    "full_name": "Kimi Antonelli",
                },
            }
        ],
        "laps": [
            {
                "record_id": 4,
                "payload": {
                    "session_key": 10,
                    "meeting_key": 1,
                    "driver_number": 12,
                    "lap_number": 1,
                    "date_start": "2025-01-01T12:00:00+00:00",
                    "lap_duration": 90.0,
                    "duration_sector_1": 30.0,
                    "duration_sector_2": 30.0,
                    "duration_sector_3": 30.0,
                    "st_speed": 300,
                    "is_pit_out_lap": False,
                },
            }
        ],
        "car_data": [
            {
                "record_id": 5,
                "payload": {
                    "session_key": 10,
                    "meeting_key": 1,
                    "driver_number": 12,
                    "date": "2025-01-01T12:00:01+00:00",
                    "speed": 300,
                    "throttle": 100,
                    "brake": 0,
                    "rpm": 10000,
                    "n_gear": 8,
                    "drs": 12,
                },
            }
        ],
        "location": [
            {
                "record_id": 6,
                "payload": {
                    "session_key": 10,
                    "meeting_key": 1,
                    "driver_number": 12,
                    "date": "2025-01-01T12:00:01+00:00",
                    "x": 50,
                    "y": 2,
                    "z": 0,
                },
            }
        ],
        "session_result": [
            {
                "record_id": 7,
                "payload": {
                    "session_key": 10,
                    "meeting_key": 1,
                    "driver_number": 12,
                    "position": 1,
                    "duration": [90.0, 89.0, 88.0],
                    "gap_to_leader": [0, 0, 0],
                },
            }
        ],
        "circuit_info": [
            {
                "record_id": 8,
                "payload": {
                    "circuitKey": 7,
                    "year": 2025,
                    "circuitName": "Test Circuit",
                    "meetingKey": 1,
                    "x": [0, 100, 100],
                    "y": [0, 0, 100],
                    "trackPositionTime": [0, 1, 2],
                    "corners": [{"number": 1, "length": 100, "trackPosition": {"x": 100, "y": 0}}],
                },
            }
        ],
    }

    result = PandasTreatment(records).build()

    assert len(result.frames["qualifying_results"]) == 3
    assert result.frames["qualifying_results"]["phase"].tolist() == ["Q1", "Q2", "Q3"]
    assert result.frames["driver_track_metrics"]["gear"].tolist() == [8]
    assert result.frames["driver_track_metrics"]["map_match_quality"].tolist() == ["matched"]
    assert result.frames["driver_lap_metrics"]["speed_max"].tolist() == [300.0]
