import numpy as np
import pandas as pd
import pytest

from f1_analytics.transform import (
    PandasTreatment,
    assign_laps,
    cumulative_reference,
    join_car_and_location,
    map_match_locations,
    parse_gap,
)


def test_parse_gap_handles_laps_and_numbers():
    assert parse_gap(0.125) == 0.125
    assert parse_gap("0.250") == 0.25
    assert parse_gap("+1 LAP") is None
    assert parse_gap(None) is None


def test_circuit_catalog_prefers_unlettered_corner_for_each_number():
    records = {
        "circuit_info": [
            {
                "record_id": 1,
                "payload": {
                    "circuitKey": 4,
                    "year": 2026,
                    "x": [0, 100, 200],
                    "y": [0, 0, 0],
                    "corners": [
                        {
                            "number": number,
                            "letter": letter,
                            "length": distance,
                            "trackPosition": {"x": distance, "y": 0},
                        }
                        for number, letter, distance in [
                            (1, "A", 60), (1, "", 50), (2, "", 100), (2, "A", 120), (3, "A", 150)
                        ]
                    ],
                },
            }
        ],
    }
    corners = PandasTreatment(records).build().frames["track_corners"]
    assert not corners.duplicated(["circuit_key", "year", "corner_number"]).any()
    assert corners.set_index("corner_number")["source_track_length"].to_dict() == {
        1: 50, 2: 100, 3: 150
    }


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
            {
                "meeting_key": 1,
                "session_key": 10,
                "driver_number": 12,
                "recorded_at": pd.Timestamp("2025-01-01 00:00:02", tz="UTC"),
                "x": -8325,
                "y": -7058,
                "z": 0,
            },
        ]
    )

    result = map_match_locations(
        locations, {1: (reference, corners)}, max_distance=10, corner_window=60
    )

    assert result["map_match_quality"].tolist() == ["matched", "matched", "unmatched"]
    assert result.loc[:1, "track_position"].tolist() == [0.25, 0.75]
    assert result.loc[:1, "corner_number"].tolist() == [1, 1]
    assert result.loc[2, ["track_position", "distance_along_track", "corner_number"]].isna().all()
    assert result.loc[2, "distance_to_reference_m"] > 250


def test_map_matching_keeps_each_car_on_its_figure_eight_branch():
    reference = pd.DataFrame(
        {
            "x": [-500, -100, 100, 800, 500, 0, 0, -500, -500],
            "y": [-720, 0, 0, 200, 900, -100, 100, 1000, -720],
            "distance_along_track": [0, 2100, 2300, 2600, 3100, 4100, 4300, 4700, 5000],
        }
    )
    points = pd.DataFrame(
        {
            "meeting_key": [1] * 4,
            "driver_number": [1, 2, 2, 1],
            "recorded_at": pd.Timestamp("2026-03-29T00:00:00Z")
            + pd.to_timedelta([1, 0, 1, 0], unit="s"),
            "x": [4, -80, 1, 0],
            "y": [1, 0, 4, -80],
        }
    )
    result = map_match_locations(points, {1: (reference, pd.DataFrame())}, max_distance=20)
    assert result["map_match_quality"].tolist() == ["matched"] * 4
    assert result.loc[0, "track_position"] == pytest.approx(0.8402)
    assert result.loc[2, "track_position"] == pytest.approx(0.4402)


def _circle_locations(progress, times):
    theta = np.linspace(0, 2 * np.pi, 601)
    radius = 5757 / (2 * np.pi)
    reference = cumulative_reference(radius * np.cos(theta), radius * np.sin(theta), [])
    points = pd.DataFrame(
        {
            "meeting_key": 1,
            "recorded_at": pd.Timestamp("2026-03-29T00:00:00Z") + pd.to_timedelta(times, unit="s"),
            "x": radius * np.cos(2 * np.pi * np.asarray(progress)),
            "y": radius * np.sin(2 * np.pi * np.asarray(progress)),
        }
    )
    return map_match_locations(points, {1: (reference, pd.DataFrame())}, max_distance=15)


def test_map_matching_rejects_a_delayed_burst_and_keeps_the_previous_anchor():
    result = _circle_locations(
        [0.05991, 0.04165, 0.97680, 0.98210, 0.99359, 0.99771, 0.08591],
        [0, 0.28, 0.44, 1.10, 1.80, 2.159, 2.439],
    )
    assert result["map_match_quality"].tolist() == ["matched"] + ["unmatched"] * 5 + ["matched"]
    assert result.loc[1:5, ["track_position", "distance_along_track"]].isna().all().all()
    assert result.loc[1:5, "distance_to_reference_m"].notna().all()
    assert result.loc[[0, 6], "track_position"].tolist() == pytest.approx([0.05991, 0.08591])


def test_map_matching_reanchors_after_consistent_rejections_or_a_long_gap():
    result = _circle_locations(
        [0.1, 0.6, 0.61, 0.62, 0.63, 0.64, 0.2],
        [0, 0.5, 1.5, 2.5, 3.5, 4.5, 10],
    )
    assert result["map_match_quality"].tolist() == [
        "matched",
        "unmatched",
        "unmatched",
        "unmatched",
        "unmatched",
        "matched",
        "matched",
    ]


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


def test_sprint_uses_qualifier_grid_when_direct_grid_is_missing():
    def session(payload):
        return {"record_id": payload["session_key"], "payload": payload}

    treatment = PandasTreatment(
        {
            "sessions": [session({"meeting_key": 1, "session_key": 11, "session_name": "Sprint"})],
            "session_context": [
                session({"meeting_key": 1, "session_key": 9, "session_name": "Sprint Qualifying"}),
                session({"meeting_key": 1, "session_key": 11, "session_name": "Sprint"}),
            ],
            "starting_grid": [
                session({"meeting_key": 1, "session_key": 11, "driver_number": 1, "position": 1})
            ],
            "sprint_grid_source": [
                session({"meeting_key": 1, "session_key": 9, "driver_number": 1, "position": 5}),
                session({"meeting_key": 1, "session_key": 9, "driver_number": 4, "position": 2}),
            ],
        }
    )
    grid = treatment._starting_grid()
    assert grid[["session_key", "driver_number", "position"]].values.tolist() == [
        [11, 1, 1],
        [11, 4, 2],
    ]


def _gps_lap_records(session, session_type):
    start = pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(days=session)
    keys = {"meeting_key": 1294, "session_key": session}
    duration = 80
    start_phase = 0.15 if session_type == "Race" else 0
    times = np.arange(duration * 4 + 1) / 4
    angle = 2 * np.pi * (times / duration + start_phase)
    return {
        "meetings": [
            {
                "record_id": 1,
                "payload": {
                    "meeting_key": 1294,
                    "circuit_key": 153,
                    "year": 2026,
                },
            }
        ],
        "sessions": [{"record_id": 2, "payload": {**keys, "session_type": session_type}}],
        "laps": [
            {
                "record_id": 3,
                "payload": {
                    **keys,
                    "driver_number": 12,
                    "lap_number": 1,
                    "is_pit_out_lap": False,
                    "date_start": start.isoformat(),
                    "lap_duration": duration,
                    "duration_sector_1": 25,
                    "duration_sector_2": 27,
                    "duration_sector_3": 28,
                    "st_speed": 225,
                },
            }
        ],
        "location": [
            {
                "record_id": 4,
                "payload": {
                    **keys,
                    "driver_number": 12,
                    "date": (start + pd.Timedelta(seconds=time)).isoformat(),
                    "x": x,
                    "y": y,
                    "z": 0,
                },
            }
            for time, x, y in zip(times, 8000 * np.cos(angle), 6000 * np.sin(angle), strict=True)
        ],
        "car_data": [
            {
                "record_id": 5,
                "payload": {
                    **keys,
                    "driver_number": 12,
                    "speed": 200,
                    "n_gear": 5,
                    "throttle": 100,
                    "brake": 0,
                    "date": (
                        start + pd.Timedelta(seconds=(0.25 - start_phase) * duration)
                    ).isoformat(),
                },
            }
        ],
    }


def test_missing_map_uses_one_qualifying_reference_across_cli_sessions(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from f1_analytics import cli

    race = _gps_lap_records(10, "Race")
    qualifying = _gps_lap_records(11, "Qualifying")
    invalid = {"record_id": 30, "payload": {"circuitKey": 153, "year": 2026, "x": [], "y": []}}
    store = Mock()
    store.records.side_effect = lambda endpoint, **_: {
        "meetings": qualifying["meetings"],
        "sessions": race["sessions"] + qualifying["sessions"],
        "circuit_info": [invalid],
    }[endpoint]
    store.session_keys_for_meeting.return_value = [10, 11]
    store.circuit_lap_records.return_value = qualifying
    store.records_for_session.side_effect = lambda _, key: {
        **{10: race, 11: qualifying}[key],
        "circuit_info": [invalid],
    }
    writer = Mock()
    monkeypatch.setattr(cli, "store_from_args", lambda _: store)
    monkeypatch.setattr(cli, "TreatmentStore", lambda _: writer)

    cli.treat(SimpleNamespace(meeting_key=1294, year=None))

    store.circuit_lap_records.assert_called_once_with(11)
    treated = [call.args[0].frames for call in writer.write.call_args_list]
    assert len(treated) == 2
    for frames in treated:
        points = frames["track_reference_points"]
        assert len(points) > 300
        np.testing.assert_allclose(points[["x", "y"]].iloc[[0, -1]], [[8000, 0], [8000, 0]])
        assert frames["circuit_versions"]["_raw_record_id"].isna().all()
        row = frames["driver_track_metrics"].iloc[0]
        assert row.map_match_quality == "matched"
        assert row.track_position == pytest.approx(0.25, abs=0.002)
    pd.testing.assert_frame_equal(
        treated[0]["track_reference_points"], treated[1]["track_reference_points"]
    )


def test_direct_build_synthesizes_only_when_the_real_reference_is_missing():
    records = _gps_lap_records(11, "Qualifying")
    fallback = PandasTreatment(records).build()
    assert fallback.frames["driver_track_metrics"].map_match_quality.tolist() == ["matched"]
    assert fallback.frames["circuit_versions"]["_raw_record_id"].isna().all()

    records["circuit_info"] = [
        {
            "record_id": 42,
            "payload": {
                "circuitKey": 153,
                "year": 2026,
                "x": [1, 5, 20],
                "y": [2, 10, 30],
            },
        }
    ]
    real = PandasTreatment(records).build()
    assert real.frames["circuit_versions"]["_raw_record_id"].tolist() == [42]
    assert real.frames["track_reference_points"].x.tolist() == [1, 5, 20]
