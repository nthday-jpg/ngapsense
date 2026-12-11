"""Opt-in checks with a fresh PostgreSQL cluster bound to loopback."""

import os
import socket
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, sleep

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import MqttConfig
from app.db.session import get_engine
from app.main import app
from app.models.tables import Base, Station, Telemetry
from app.services.ingestion import ingest_message


@pytest.fixture(scope="module")
def isolated_postgresql(tmp_path_factory):
    server_bin = os.environ.get("NGAPSENSE_TEST_POSTGRES_BIN")
    if not server_bin:
        pytest.skip("Set NGAPSENSE_TEST_POSTGRES_BIN to run an isolated PostgreSQL cluster")
    bin_dir = Path(server_bin).resolve(strict=True)
    suffix = ".exe" if os.name == "nt" else ""
    initdb, postgres, pg_ctl = (bin_dir / f"{name}{suffix}" for name in ("initdb", "postgres", "pg_ctl"))
    directory = tmp_path_factory.mktemp("ngapsense-postgresql")
    cluster = directory / "cluster"
    subprocess.run(
        [initdb, "-D", cluster, "-U", "postgres", "--auth", "trust", "--encoding", "UTF8", "--no-locale"],
        check=True, capture_output=True, timeout=60,
    )
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]

    with (directory / "postgres.log").open("wb") as log:
        server = subprocess.Popen(
            [postgres, "-D", cluster, "-h", "127.0.0.1", "-p", str(port), "-k", ""],
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = monotonic() + 20
            while True:
                try:
                    with psycopg.connect(
                        host="127.0.0.1", hostaddr="127.0.0.1", port=port, user="postgres",
                        dbname="postgres", sslmode="disable", connect_timeout=1,
                    ) as connection:
                        row = connection.execute("SHOW data_directory").fetchone()
                        if row is None or Path(row[0]).resolve() != cluster.resolve():
                            pytest.fail("The test port is serving another PostgreSQL cluster")
                    break
                except psycopg.OperationalError:
                    if server.poll() is not None or monotonic() >= deadline:
                        pytest.fail(f"Isolated PostgreSQL did not start. See {log.name}")
                    sleep(0.1)
            yield f"postgresql+psycopg://postgres@127.0.0.1:{port}/postgres?hostaddr=127.0.0.1&sslmode=disable"
        finally:
            if server.poll() is None:
                try:
                    subprocess.run([pg_ctl, "-D", cluster, "-m", "fast", "stop"], check=True, timeout=20)
                finally:
                    if server.poll() is None:
                        server.kill()
                    server.wait(timeout=10)


@pytest.fixture
def postgres_engine(isolated_postgresql, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", isolated_postgresql)
    engine = get_engine()
    Base.metadata.create_all(engine)
    return engine


def test_statement_timeout_and_session_settings_survive_rollback(postgres_engine):
    with postgres_engine.begin() as connection, postgres_engine.begin() as other:
        for session in (connection, other):
            assert session.scalar(text("SHOW statement_timeout")) == "5s"
            assert session.scalar(text("SHOW lock_timeout")) == "2s"
        with pytest.raises(DBAPIError) as exc:
            connection.execute(text("SELECT pg_sleep(10)"))
        assert exc.value.orig.sqlstate == "57014"
        connection.rollback()
    with postgres_engine.connect() as connection:
        assert connection.scalar(text("SHOW statement_timeout")) == "5s"
        assert connection.scalar(text("SELECT 1")) == 1


def test_lock_timeout_rolls_back_ingestion_and_rest_recovers(postgres_engine, caplog):
    device = "lock-test"
    config = MqttConfig(enabled=True, allowed_device_ids=frozenset({device}))
    payload = b'{"device_id":"lock-test","water_level":5,"rain_mm":null,"rain_rate":null}'
    topic = f"ngapsense/{device}/telemetry"
    with TestClient(app) as api:
        with postgres_engine.begin() as blocker:
            # Block the telemetry insert after station creation in the ingestion transaction.
            blocker.execute(text("LOCK TABLE telemetry IN ACCESS EXCLUSIVE MODE"))
            ingest_message(postgres_engine, config, topic, payload, retained=False, received_at=datetime.now(UTC))
            assert "SQLSTATE 55P03" in caplog.text
            assert blocker.scalar(select(Station).where(Station.device_id == device)) is None
        with postgres_engine.connect() as connection:
            # A table lock can block a station read while the health query still completes.
            connection.execute(text("LOCK TABLE stations IN ACCESS EXCLUSIVE MODE"))
            response = api.get("/stations")
            assert (response.status_code, response.json()) == (503, {"detail": "Database unavailable"})
            assert api.get("/health/db").json() == {"database": "connected"}
        assert postgres_engine.pool.checkedout() == 0
        ingest_message(postgres_engine, config, topic, payload, retained=False, received_at=datetime.now(UTC))
        assert api.get(f"/stations/{device}/latest").json()["reading"]["water_level"] == 5
        with postgres_engine.connect() as connection:
            assert connection.scalar(select(Telemetry.water_level).where(Telemetry.device_id == device)) == 5
