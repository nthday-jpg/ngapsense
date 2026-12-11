"""Opt-in checks with a fresh PostgreSQL cluster bound to loopback."""

import os
import socket
import subprocess
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import MqttConfig
from app.db import init_db, reset_db
from app.db.live_demo import DEMO_LOCK, load_demo_stations, write_samples
from app.db.session import get_engine
from app.main import app
from app.models.tables import Alert, Base, Station, Telemetry, User, WaterAlertRule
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
def empty_postgres_engine(isolated_postgresql, monkeypatch):
    cluster = create_engine(isolated_postgresql, isolation_level="AUTOCOMMIT")
    name = f"test_{uuid4().hex}"
    try:
        with cluster.connect() as connection:
            connection.execute(text(f"CREATE DATABASE {name}"))
    finally:
        cluster.dispose()
    url = make_url(isolated_postgresql).set(database=name)
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    return get_engine()


@pytest.fixture
def postgres_engine(empty_postgres_engine):
    engine = empty_postgres_engine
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
    config = MqttConfig()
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
            response = api.get("/dashboard")
            assert (response.status_code, response.json()) == (503, {"detail": "Database unavailable"})
            assert api.get("/health/db").json() == {"database": "connected"}
        assert postgres_engine.pool.checkedout() == 0
        ingest_message(postgres_engine, config, topic, payload, retained=False, received_at=datetime.now(UTC))
        assert api.get(f"/stations/{device}/latest").json()["reading"]["water_level"] == 5
        with postgres_engine.connect() as connection:
            assert connection.scalar(select(Telemetry.water_level).where(Telemetry.device_id == device)) == 5


def test_upgrade_initializes_missing_rule_table_and_recovers_ingestion(empty_postgres_engine, caplog):
    engine = empty_postgres_engine
    Base.metadata.create_all(engine, tables=[
        table for table in Base.metadata.sorted_tables if table is not WaterAlertRule.__table__
    ])
    timestamp = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="existing"))
        db.flush()
        db.add(Telemetry(device_id="existing", timestamp=timestamp, water_level=11))

    topic = "ngapsense/after-upgrade/telemetry"
    payload = b'{"water_level":12,"rain_mm":null,"rain_rate":null}'
    with TestClient(app) as api:
        assert api.get("/health").status_code == 200
        assert api.get("/stations").json()["items"][0]["device_id"] == "existing"
        assert api.get("/health/db").json() == {"database": "connected"}
        ingest_message(engine, MqttConfig(), topic, payload, retained=False, received_at=timestamp)
        assert "SQLSTATE 42P01" in caplog.text and init_db.SCHEMA_INIT_COMMAND in caplog.text
        assert api.get("/stations/after-upgrade/latest").status_code == 404

        init_db.main()
        init_db.main()
        assert "water_alert_rules" in inspect(engine).get_table_names()
        assert api.get("/health/db").json() == {"database": "connected"}
        assert api.get("/stations/existing/latest").json()["reading"]["water_level"] == 11
        ingest_message(engine, MqttConfig(), topic, payload, retained=False, received_at=timestamp)
        assert api.get("/stations/after-upgrade/latest").json()["reading"]["water_level"] == 12


def test_missing_telemetry_does_not_prevent_station_list_or_status(empty_postgres_engine):
    engine = empty_postgres_engine
    Base.metadata.create_all(engine, tables=[table for table in Base.metadata.sorted_tables if table is not Telemetry.__table__])
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="existing"))

    with TestClient(app) as api:
        health = api.get("/health/db")
        assert health.status_code == 200
        assert health.json() == {"database": "connected"}
        assert api.get("/stations").status_code == 200
        assert api.get("/stations/existing/status").status_code == 200
        assert api.get("/stations/existing/latest").status_code == 500
        assert api.get("/dashboard").status_code == 500


def test_dashboard_query_count_on_postgresql(postgres_engine):
    engine = postgres_engine
    statements = []

    def count(_conn, _cursor, statement, *_rest):
        statements.append(statement)

    with TestClient(app) as api:
        assert api.get("/dashboard").json() == {"items": []}
        for count_stations in (1, 4, 12, 48):
            with Session(engine) as db, db.begin():
                profiles = load_demo_stations(db, count_stations)
                db.flush()
                now = datetime.now(UTC)
                write_samples(db, profiles, now, heartbeat=False)
            event.listen(engine, "before_cursor_execute", count)
            try:
                response = api.get("/dashboard")
            finally:
                event.remove(engine, "before_cursor_execute", count)
            assert response.status_code == 200
            items = response.json()["items"]
            assert len(items) == count_stations
            assert all(item["reading"] is not None and not item["online"] for item in items)
            assert len(statements) == 1
            statements.clear()


def test_dashboard_agrees_with_station_details_and_keeps_latest_nulls(postgres_engine):
    now = datetime.now(UTC)
    with Session(postgres_engine) as db, db.begin():
        db.add_all([
            Station(device_id="empty"),
            Station(device_id="live", mqtt_online=True, last_heartbeat_at=now, status_at=now),
            Station(device_id="expired", mqtt_online=True, last_heartbeat_at=now - timedelta(seconds=90)),
            Station(device_id="last-will", mqtt_online=False, last_heartbeat_at=now),
        ])
        db.flush()
        db.add_all([
            Telemetry(device_id="live", timestamp=now + timedelta(seconds=5), water_level=0),
            Telemetry(device_id="last-will", timestamp=now, water_level=42),
            Telemetry(device_id="last-will", timestamp=now, rain_mm=0, rain_rate=0),
            Telemetry(device_id="last-will", timestamp=now - timedelta(seconds=5), water_level=99),
        ])

    with TestClient(app) as api:
        response = api.get("/dashboard")
        assert response.status_code == 200
        items = response.json()["items"]
        summaries = api.get("/stations").json()["items"]
        assert [item["device_id"] for item in items] == [station["device_id"] for station in summaries]
        for item, summary in zip(items, summaries, strict=True):
            path = f"/stations/{item['device_id']}"
            status = api.get(f"{path}/status").json()
            assert item == status | {"reading": api.get(f"{path}/latest").json()["reading"]}
            assert {field: item[field] for field in summary} == summary

    by_id = {item["device_id"]: item for item in items}
    assert by_id["empty"]["reading"] is None
    assert not by_id["expired"]["online"]
    assert by_id["live"]["online"]
    assert by_id["live"]["reading"]["water_level"] == 0
    assert by_id["live"]["timestamp"] != by_id["live"]["reading"]["timestamp"]
    assert not by_id["last-will"]["online"]
    assert by_id["last-will"]["reading"]["water_level"] is None
    assert by_id["last-will"]["reading"]["rain_mm"] == 0


def test_demo_batches_and_reset_are_consistent_on_postgresql(postgres_engine):
    engine = postgres_engine
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        profiles = load_demo_stations(db, 48)
        db.add(User(username="test-only", password_hash="test-only"))
        db.flush()
        db.add_all([WaterAlertRule(device_id=profile.device_id, threshold_cm=0) for profile in profiles])
        db.execute(text("CREATE TABLE unrelated (id integer PRIMARY KEY)"))
        db.execute(text("INSERT INTO unrelated VALUES (9)"))
    with Session(engine) as db, db.begin():
        write_samples(db, profiles, now, heartbeat=True)
        write_samples(db, profiles, now, heartbeat=False)
        assert db.scalar(select(func.count(Telemetry.id))) == 96
        assert db.scalar(select(func.count(Alert.id))) == 48

    preview = StringIO()
    with engine.begin() as connection, redirect_stdout(preview):
        assert not reset_db.reset_database(connection, confirm=False)
        assert connection.scalar(select(func.count(User.id))) == 1
    output = preview.getvalue()
    assert all(f"{table}: " in output for table in Base.metadata.tables)
    assert "user accounts and water alert rules" in output and "unrelated" not in output
    assert f"{engine.url.database}.public" in output

    with engine.begin() as simulator:
        assert simulator.scalar(select(func.pg_try_advisory_xact_lock(DEMO_LOCK)))
        with engine.begin() as reset:
            with pytest.raises(RuntimeError, match="Stop the live demo"):
                reset_db.reset_database(reset, confirm=True)

    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE external_fk (device_id text REFERENCES stations)"))
    with pytest.raises(DBAPIError), engine.begin() as connection:
        reset_db.reset_database(connection, confirm=True)
    with engine.begin() as connection:
        assert connection.scalar(select(func.count(Telemetry.id))) == 96
        connection.execute(text("DROP TABLE external_fk"))
        assert reset_db.reset_database(connection, confirm=True)
        assert set(inspect(connection).get_table_names()) == {*Base.metadata.tables, "unrelated"}
        for table in Base.metadata.tables.values():
            assert connection.scalar(select(func.count()).select_from(table)) == 0
        assert connection.scalar(text("SELECT id FROM unrelated")) == 9
