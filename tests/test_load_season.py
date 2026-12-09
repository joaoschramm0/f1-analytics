import json
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, call

import psycopg
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "load-season-2026"


@pytest.fixture
def loader(tmp_path):
    source = SCRIPT.read_text().split("<<'PY'\n", 1)[1].removesuffix("\nPY\n")
    namespace = {"__name__": "season_loader_test"}
    exec(compile(source, str(SCRIPT), "exec"), namespace)
    namespace["STATUS"] = tmp_path / "status.json"
    namespace["EXPORT"] = tmp_path / "export"
    namespace["sleep"] = Mock()
    return namespace


def test_season_loader_dry_run():
    subprocess.run(["bash", "-n", SCRIPT], check=True)
    default = subprocess.run([SCRIPT, "--dry-run"], check=True, capture_output=True, text=True)
    assert "Simulação: 20 GPs" in default.stdout
    assert default.stdout.splitlines()[1].split()[1:] == [
        "1284",
        "1285",
        "1286",
        "1287",
        "1288",
        "1289",
        "1290",
        "1291",
        "1292",
        "1293",
        "1294",
        "1295",
        "1308",
        "1296",
        "1297",
        "1298",
        "1299",
        "1300",
        "1301",
        "1302",
    ]
    assert "a cada 4 GPs" in default.stdout
    first_batch = subprocess.run(
        [SCRIPT, "--dry-run", "1284", "1285", "--no-cloud-sync", "1286", "1287", "1288"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "Fila: 1284 1285 1286 1287 1288" in first_batch.stdout
    assert "R2 e Neon desativados." in first_batch.stdout


def test_season_loader_protects_existing_and_excluded_meetings():
    result = subprocess.run(
        [SCRIPT, "--dry-run", "1279", "1282", "1304"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "1279, 1282, 1304" in result.stderr


def test_retry_flags_in_dry_run():
    result = subprocess.run(
        [SCRIPT, "--dry-run", "--continue-on-error", "--gp-retries", "0", "--sync-first"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "Retentativas por GP: 0." in result.stdout
    assert "R2 e Neon também antes da fila." in result.stdout
    assert "A fila continua mesmo se um GP falhar." in result.stdout
    invalid = subprocess.run(
        [SCRIPT, "--dry-run", "--gp-retries", "-1"], capture_output=True, text=True
    )
    assert invalid.returncode == 2
    assert "--gp-retries deve ser maior ou igual a zero" in invalid.stderr


@pytest.mark.parametrize(
    ("stderr", "summary"),
    [
        (
            "psycopg.errors.QueryCanceled: canceling statement due to statement timeout",
            "O PostgreSQL excedeu o limite de tempo da operação.",
        ),
        (
            "unknown failure",
            "O comando retornou um erro sem diagnóstico seguro para o log.",
        ),
    ],
)
def test_failed_command_reports_only_safe_diagnostic(loader, tmp_path, stderr, summary):
    secrets = (
        "postgresql://f1:database-password@localhost/f1",
        "https://runner:upload-password@example.invalid/?key=url-token",
        "host=localhost password='quoted secret'",
        "Authorization: Bearer header-token",
        "opaque-environment-value",
    )
    command = """
import os, sys
print("unparseable output")
print(sys.argv[1], file=sys.stderr)
print(os.environ["R2_SECRET_ACCESS_KEY"], file=sys.stderr)
sys.exit(1)
"""
    with pytest.raises(RuntimeError) as caught:
        loader["run"](
            [sys.executable, "-c", command, "\n".join([stderr, *secrets[:-1]])],
            "Limpeza verificada",
            report=tmp_path / "prune-1284.json",
            env={"R2_SECRET_ACCESS_KEY": secrets[-1]},
        )
    assert str(caught.value) == f"Limpeza verificada falhou (código 1). {summary}"
    assert all(secret not in str(caught.value) for secret in secrets)
    assert not (tmp_path / "prune-1284.json").exists()


@pytest.mark.parametrize("pruned", [False, True])
def test_season_loader_vacuums_each_table_without_parallel_workers(loader, pruned):
    loader["export_state"] = Mock(return_value=(True, pruned))
    loader["run"] = Mock()
    connection = Mock()
    progress = {"pending_cleanup": [1284]}

    assert loader["process_meeting"](connection, 1284, progress) == "completed"

    assert loader["run"].call_count == int(not pruned)
    assert connection.execute.call_args_list == [
        call("VACUUM (PARALLEL 0) core.car_telemetry"),
        call("VACUUM (PARALLEL 0) core.location_samples"),
        call("VACUUM (PARALLEL 0) mart.driver_track_metrics"),
        call("VACUUM (PARALLEL 0) raw.api_records"),
        call("VACUUM (PARALLEL 0) raw.response_records"),
    ]
    assert progress["pending_cleanup"] == []


def test_vacuum_error_logs_exc_class_and_preserves_pending_cleanup(loader, tmp_path, monkeypatch):
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"pending_cleanup": [1284]}))
    loader["STATUS"] = status
    loader["EXPORT"] = tmp_path / "export"
    loader["export_state"] = Mock(return_value=(True, True))
    loader["run"] = Mock()
    connection = Mock()
    secret = "postgresql://user:database-password@db.example.invalid/f1"
    connection.execute.side_effect = psycopg.errors.DiskFull(secret)
    connect = Mock(return_value=nullcontext(connection))
    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--no-cloud-sync", "1284"])

    with pytest.raises(SystemExit) as caught:
        loader["main"]()
    assert caught.value.code == "GP 1284: falha durante a carga (DiskFull)."
    assert secret not in caught.value.code
    saved = json.loads(status.read_text())
    assert saved["pending_cleanup"] == [1284]
    assert saved["failed"] == [1284]
    assert saved["completed"] == []
    assert saved["errors"] == {"1284": caught.value.code}
    assert saved["meeting_durations"] == {}
    assert saved["current_stage"] == "meeting_failed"
    assert connect.call_count == 2
    loader["sleep"].assert_called_once_with(loader["GP_RETRY_DELAY"])
    loader["run"].assert_not_called()


def test_continues_after_failed_gp_and_syncs_before_exit(loader, monkeypatch, capsys):
    status = loader["STATUS"]
    secret = "postgresql://user:database-password@db.example.invalid/f1"
    syncs = []
    attempts = []
    monkeypatch.setattr(psycopg, "connect", Mock(side_effect=lambda *a, **k: nullcontext(Mock())))

    def process_meeting(_connection, meeting, progress):
        attempts.append(meeting)
        loader["set_stage"](progress, "ingest")
        if meeting == 1286:
            raise psycopg.errors.DiskFull(secret)
        return "completed"

    def sync_cloud():
        syncs.append(json.loads(status.read_text()))

    loader["process_meeting"] = process_meeting
    loader["sync_cloud"] = sync_cloud
    loader["monotonic"] = Mock(side_effect=[10, 30, 42.25])
    monkeypatch.setattr(
        sys,
        "argv",
        [str(SCRIPT), "--continue-on-error", "--sync-first", "--gp-retries", "2", "1286", "1287"],
    )

    with pytest.raises(SystemExit) as caught:
        loader["main"]()
    assert caught.value.code == 1
    assert attempts == [1286, 1286, 1286, 1287]
    assert loader["sleep"].call_args_list == [call(loader["GP_RETRY_DELAY"])] * 2
    assert [sync["current_stage"] for sync in syncs] == ["sync_first", "sync_final"]
    assert syncs[0]["current_meeting_key"] is None
    assert syncs[0]["completed"] == []
    assert syncs[1]["completed"] == [1287]
    assert syncs[1]["failed"] == [1286]
    saved = json.loads(status.read_text())
    assert saved["errors"] == {"1286": "GP 1286: falha durante a carga (DiskFull)."}
    assert saved["meeting_durations"] == {"1287": 12.25}
    assert saved["current_stage"] == "finished_with_errors"
    assert saved["last_cloud_sync"]
    log = capsys.readouterr().out
    assert "+00:00] GP 1286: iniciando" in log
    assert "GP 1287: completed (12.25 s)." in log
    assert "R2 e Neon: iniciando sincronização (sync_final)." in log
    assert secret not in log and secret not in status.read_text()


@pytest.mark.parametrize(("retries", "expected"), [(0, 1), (1, 2)])
def test_retry_recovers_without_cloud_sync(loader, monkeypatch, retries, expected):
    process = Mock(side_effect=[loader["LoaderError"]("Falha temporária."), "completed"])
    loader["process_meeting"] = process
    loader["sync_cloud"] = Mock()
    monkeypatch.setattr(psycopg, "connect", Mock(side_effect=lambda *a, **k: nullcontext(Mock())))
    monkeypatch.setattr(
        sys,
        "argv",
        [str(SCRIPT), "--sync-first", "--no-cloud-sync", "--gp-retries", str(retries), "1286"],
    )
    if retries:
        loader["main"]()
    else:
        with pytest.raises(SystemExit, match="Falha temporária"):
            loader["main"]()
    assert process.call_count == expected
    loader["sync_cloud"].assert_not_called()
    saved = json.loads(loader["STATUS"].read_text())
    assert saved["failed"] == ([] if retries else [1286])
    if retries:
        assert saved["errors"] == {}
        assert saved["completed"] == [1286]


def test_queue_continues_after_failed_batch_sync(loader, monkeypatch, capsys):
    secret = "/private/credential-file"
    syncs = []
    status = loader["STATUS"]
    loader["process_meeting"] = Mock(side_effect=["completed", "skipped"])
    monkeypatch.setattr(psycopg, "connect", Mock(side_effect=lambda *a, **k: nullcontext(Mock())))
    monkeypatch.setattr(
        sys,
        "argv",
        [str(SCRIPT), "--continue-on-error", "--sync-every", "1", "1286", "1287"],
    )

    def sync_cloud():
        syncs.append(json.loads(status.read_text()))
        if len(syncs) == 1:
            raise OSError(secret)

    loader["sync_cloud"] = sync_cloud
    loader["main"]()

    assert [sync["current_stage"] for sync in syncs] == ["sync_batch", "sync_batch"]
    assert syncs[0]["skipped"] == []
    assert syncs[1]["skipped"] == [1287]
    assert "Falha durante a sincronização (OSError)." in syncs[1]["cloud_sync_error"]
    saved = json.loads(status.read_text())
    assert saved["current_stage"] == "finished"
    assert saved["cloud_sync_error"] is None
    assert secret not in capsys.readouterr().out and secret not in status.read_text()
