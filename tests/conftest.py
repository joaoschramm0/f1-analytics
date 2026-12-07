import os
import shutil
import subprocess
from pathlib import Path

import pytest
from psycopg.conninfo import make_conninfo

from f1_analytics.raw_store import RawStore


@pytest.fixture
def isolated_store(tmp_path):
    """A fresh instance with a private socket and network access disabled."""
    pytest.importorskip("pyarrow")
    pg_config = shutil.which("pg_config")
    if not pg_config or os.geteuid() == 0:
        pytest.skip("Local PostgreSQL binaries and an unprivileged user are required")
    bindir = Path(subprocess.check_output([pg_config, "--bindir"], text=True).strip())
    initdb, ctl = bindir / "initdb", bindir / "pg_ctl"
    if not initdb.exists() or not ctl.exists():
        pytest.skip("PostgreSQL server binaries are not installed")
    db, sock = tmp_path / "pg", tmp_path / "sock"
    sock.mkdir()
    subprocess.run([initdb, "-A", "trust", "-D", db], check=True, capture_output=True)
    subprocess.run(
        [ctl, "-D", db, "-l", db / "server.log", "-o", f"-h '' -k {sock}", "-w", "start"],
        check=True,
        capture_output=True,
    )
    try:
        store = RawStore.from_dsn(make_conninfo(host=str(sock), dbname="postgres"))
        try:
            store.initialize()
            yield store
        finally:
            store.close()
    finally:
        subprocess.run([ctl, "-D", db, "-m", "fast", "-w", "stop"], check=True, capture_output=True)
