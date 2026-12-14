"""Opt-in checks with a fresh PostgreSQL cluster bound to loopback."""

import json
import os
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.auth import password_hasher
from app.core.config import MqttConfig
from app.db import init_db, reset_db
from app.db.live_demo import DEMO_LOCK, backfill_history, load_demo_stations, run_demo, write_samples
from app.db.session import get_engine
from app.main import app
from app.models.tables import Alert, Base, Station, Telemetry, User, WaterAlertRule
from app.services import chatbot
from app.services.ingestion import ingest_message

CHATBOT_ROLE_SQL = Path(chatbot.__file__).resolve().parents[1] / "db" / "chatbot_role.sql"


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


def install_chatbot_role(engine):
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql(CHATBOT_ROLE_SQL.read_text(encoding="utf-8"), execution_options={"no_parameters": True})


@pytest.fixture
def chatbot_database(postgres_engine, chatbot_inference, monkeypatch):
    with postgres_engine.begin() as connection:
        connection.exec_driver_sql("INSERT INTO public.stations (device_id) VALUES ('station-a')")
        connection.exec_driver_sql("INSERT INTO public.users (username, password_hash) VALUES ('test-user', 'test-hash')")
        connection.exec_driver_sql("""
            INSERT INTO public.telemetry (device_id, timestamp, water_level, rain_mm, rain_rate)
            SELECT 'station-a', TIMESTAMPTZ '2026-12-07 00:00:00+00' + i * INTERVAL '1 second',
                   CASE WHEN i = 1 THEN NULL ELSE i - 2 END, 0, 0
            FROM generate_series(1, 53) AS i
        """)
    install_chatbot_role(postgres_engine)
    role_url = postgres_engine.url.set(drivername="postgresql", username="ngapsense_chatbot")
    dsn = role_url.render_as_string(hide_password=False)
    monkeypatch.setenv("CHATBOT_DATABASE_URL", dsn)
    return dsn


def test_chat_executes_with_dedicated_role_and_sends_bounded_data(
    chatbot_database, chatbot_inference, admin_headers, monkeypatch,
):
    sql = """
        WITH readings AS (
            SELECT t.device_id, t.water_level::numeric AS cm, t.timestamp,
                   ROW_NUMBER() OVER (ORDER BY t.timestamp, t.id) AS position
            FROM public.telemetry t JOIN public.stations s USING (device_id)
            WHERE s.device_id = 'station-a'
        )
        SELECT device_id, cm, timestamp FROM readings ORDER BY position;
    """.strip()
    connections = []
    connect = psycopg.connect
    question = "Liệt kê số đo tại trạm station-a."

    def connect_chatbot(dsn="", **options):
        connection = connect(dsn, **options)
        if dsn == chatbot_database:
            connections.append(connection)
        return connection

    monkeypatch.setattr(chatbot.psycopg, "connect", connect_chatbot)

    def respond(**request):
        content = request["messages"][-1]["content"]
        if content == question:
            assert "public.telemetry" in request["messages"][0]["content"]
            return json.dumps({"sql": sql, "message": None})
        data = json.loads(content)
        assert len(connections) == 1 and connections[0].closed
        assert data["question"] == question and data["sql"] == sql and data["truncated"] is True
        assert data["columns"] == ["device_id", "cm", "timestamp"]
        assert len(data["rows"]) == 50
        assert data["rows"][0] == ["station-a", None, "2026-12-07 00:00:01+00:00"]
        assert data["rows"][1] == ["station-a", "0", "2026-12-07 00:00:02+00:00"]
        return "Có 50 dòng được hiển thị. Dòng đầu thiếu số đo mực nước."

    chatbot_inference.side_effect = respond
    with TestClient(app, headers=admin_headers) as client:
        response = client.post("/chat", json={"message": question})
    assert response.status_code == 200
    assert response.json() == {"answer": "Có 50 dòng được hiển thị. Dòng đầu thiếu số đo mực nước.", "sql": sql}
    assert chatbot_inference.call_count == 2


def test_chat_postgresql_denies_writes_and_private_data(chatbot_database):
    for sql in (
        "UPDATE public.stations SET mqtt_online = true",
        "SELECT password_hash FROM public.users",
        "SELECT email FROM public.users",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(chatbot_database) as connection:
            connection.execute(sql)

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction), psycopg.connect(chatbot_database) as connection:
        connection.read_only = True
        connection.execute("CREATE TEMP TABLE denied (id integer)")

    assert chatbot._read_query(chatbot_database, "SELECT current_setting('transaction_read_only') AS mode") == (
        ["mode"], [("on",)], False,
    )


def test_chat_sql_failure_and_timeout_keep_other_routes_available(chatbot_database, chatbot_inference, admin_headers):
    with TestClient(app, headers=admin_headers) as client:
        for sql in (
            "SELECT missing_column FROM public.telemetry",
            "SELECT 1; SELECT 2",
            "WITH changed AS (UPDATE public.stations SET mqtt_online = true RETURNING *) SELECT * FROM changed",
            "SELECT pg_sleep(4)",
        ):
            chatbot_inference.reset_mock()
            chatbot_inference.return_value = json.dumps({"sql": sql, "message": None})
            response = client.post("/chat", json={"message": "Mực nước?"})
            assert response.status_code == 200 and response.json()["sql"] is None
            assert response.json()["answer"].startswith("Truy vấn vượt quá" if "pg_sleep" in sql else "Không thực hiện")
            assert sql not in response.text
            assert chatbot_inference.call_count == 1
        dashboard_response = client.get("/dashboard")
        assert dashboard_response.status_code == 200
        assert dashboard_response.json()[0]["device_id"] == "station-a"


def test_chat_rejects_the_main_database_role(postgres_engine):
    dsn = postgres_engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    with pytest.raises(chatbot.HTTPException) as error:
        chatbot._read_query(dsn, "SELECT 1")
    assert error.value.status_code == 503


def test_concurrent_registration_keeps_one_postgresql_account(postgres_engine, registration_key, monkeypatch):
    hash_password = password_hasher.hash
    before_insert = Barrier(2, timeout=10)

    def synchronized_hash(password):
        before_insert.wait()
        return hash_password(password)

    monkeypatch.setattr(password_hasher, "hash", synchronized_hash)
    payload = {"username": "admin", "password": "example-password", "registration_key": registration_key}
    with TestClient(app) as api, ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(api.post, "/auth/register", json=payload)
        second = workers.submit(api.post, "/auth/register", json=payload)
        assert sorted([first.result().status_code, second.result().status_code]) == [201, 409]
        login = api.post("/auth/login", json={"username": payload["username"], "password": payload["password"]})
        assert login.status_code == 200
        assert api.get("/dashboard", headers={"Authorization": f"Bearer {login.json()['access_token']}"}).json() == []
    with Session(postgres_engine) as db:
        assert db.scalars(select(User.username)).all() == ["admin"]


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


def test_lock_timeout_rolls_back_ingestion_and_rest_recovers(postgres_engine, caplog, admin_headers):
    device = "lock-test"
    config = MqttConfig()
    payload = b'{"device_id":"lock-test","water_level":5,"rain_mm":null,"rain_rate":null}'
    topic = f"ngapsense/{device}/telemetry"
    with TestClient(app, headers=admin_headers) as api:
        with postgres_engine.begin() as blocker:
            # Block the telemetry insert after station creation in the ingestion transaction.
            blocker.execute(text("LOCK TABLE telemetry IN ACCESS EXCLUSIVE MODE"))
            ingest_message(postgres_engine, config, topic, payload, retained=False, received_at=datetime.now(UTC))
            assert f"Could not process MQTT telemetry for {device}" in caplog.text
            assert blocker.scalar(select(Station).where(Station.device_id == device)) is None
        with postgres_engine.connect() as connection:
            # The dashboard returns a temporary error while the table is locked.
            connection.execute(text("LOCK TABLE stations IN ACCESS EXCLUSIVE MODE"))
            response = api.get("/dashboard")
            assert (response.status_code, response.json()) == (503, {"detail": "Database unavailable"})
        assert postgres_engine.pool.checkedout() == 0
        ingest_message(postgres_engine, config, topic, payload, retained=False, received_at=datetime.now(UTC))
        assert api.get("/dashboard").json()[0]["reading"]["water_level"] == 5
        with postgres_engine.connect() as connection:
            assert connection.scalar(select(Telemetry.water_level).where(Telemetry.device_id == device)) == 5


def test_upgrade_initializes_missing_rule_table_and_recovers_ingestion(empty_postgres_engine, caplog, admin_headers):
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
    with TestClient(app, headers=admin_headers) as api:
        ingest_message(engine, MqttConfig(), topic, payload, retained=False, received_at=timestamp)
        assert "Could not process MQTT telemetry for after-upgrade" in caplog.text

        init_db.main()
        init_db.main()
        assert "water_alert_rules" in inspect(engine).get_table_names()
        stations = api.get("/dashboard").json()
        assert [(station["device_id"], station["reading"]["water_level"], station["current_level"]) for station in stations] == [
            ("existing", 11, 0),
        ]
        ingest_message(engine, MqttConfig(), topic, payload, retained=False, received_at=timestamp)
        assert [station["current_level"] for station in api.get("/dashboard").json()] == [1, 0]
        path = "/stations/after-upgrade/water-alert"
        assert api.put(path, json={"watch_cm": 20, "warning_cm": 20, "danger_cm": 45}).status_code == 422
        edited = {"watch_cm": 15, "warning_cm": 25, "danger_cm": 50}
        assert api.put(path, json=edited).json() == edited | {"current_level": 1}


def test_init_creates_current_station_columns(empty_postgres_engine):
    init_db.main()
    schema = inspect(empty_postgres_engine)
    assert set(schema.get_table_names()) == set(Base.metadata.tables)
    assert {column["name"] for column in schema.get_columns("stations")} == {
        "device_id", "mqtt_online", "last_heartbeat_at",
    }
    assert next(column["type"].timezone for column in schema.get_columns("telemetry") if column["name"] == "timestamp")


def test_email_migration_preserves_existing_login_and_blocks_chatbot(postgres_engine):
    password = "existing-password"
    with postgres_engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE public.users DROP COLUMN email")
        user_id = connection.scalar(text(
            "INSERT INTO public.users (username, password_hash) VALUES ('existing', :hash) RETURNING id"
        ), {"hash": password_hasher.hash(password)})
    install_chatbot_role(postgres_engine)
    with postgres_engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE public.users ADD COLUMN IF NOT EXISTS email TEXT NOT NULL DEFAULT ''")
        assert connection.scalar(text(
            "SELECT has_column_privilege('ngapsense_chatbot', 'public.users', 'email', 'SELECT')"
        )) is False

    with TestClient(app) as api:
        login = api.post("/auth/login", json={"username": "existing", "password": password})
        assert login.status_code == 200 and login.json()["email"] == ""
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        assert api.put("/auth/email", headers=headers, json={"email": "new@example.com"}).status_code == 200
    with Session(postgres_engine) as db:
        assert db.get_one(User, user_id).email == "new@example.com"


def test_dashboard_query_count_on_postgresql(postgres_engine, admin_headers):
    engine = postgres_engine
    statements = []

    def count(_conn, _cursor, statement, *_rest):
        statements.append(statement)

    with TestClient(app, headers=admin_headers) as api:
        assert api.get("/dashboard").json() == []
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
            items = response.json()
            assert len(items) == count_stations
            assert all(item["reading"] is not None and not item["online"] for item in items)
            assert len(statements) == 1
            statements.clear()


def test_dashboard_connectivity_and_latest_match_history(postgres_engine, admin_headers):
    now = datetime.now(UTC)
    with Session(postgres_engine) as db, db.begin():
        db.add_all([
            Station(device_id="empty"),
            Station(device_id="live", mqtt_online=True, last_heartbeat_at=now),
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

    with TestClient(app, headers=admin_headers) as api:
        response = api.get("/dashboard")
        assert response.status_code == 200
        items = response.json()
        assert [item["device_id"] for item in items] == ["empty", "expired", "last-will", "live"]
        # Both offsets refer to the same UTC instant. The latest timestamp tie goes to the larger ID.
        vietnam = timezone(timedelta(hours=7))
        bounds = {"start": now.astimezone(vietnam).isoformat(), "end": now.isoformat()}
        history = api.get("/stations/last-will/history", params=bounds).json()
        assert len(history) == 2
        assert items[2]["reading"] == history[-1]
        assert datetime.fromisoformat(history[-1]["timestamp"]) == now

    by_id = {item["device_id"]: item for item in items}
    assert by_id["empty"]["reading"] is None
    assert not by_id["expired"]["online"]
    assert by_id["live"]["online"]
    assert by_id["live"]["reading"]["water_level"] == 0
    assert by_id["live"]["last_heartbeat_at"] != by_id["live"]["reading"]["timestamp"]
    assert not by_id["last-will"]["online"]
    assert by_id["last-will"]["reading"]["water_level"] is None
    assert by_id["last-will"]["reading"]["rain_mm"] == 0


def test_demo_backfills_six_hours_for_the_history_api(postgres_engine, admin_headers):
    now = datetime.now(UTC)
    device_id = "demo-esp32-existing"
    existing = [(now - timedelta(hours=4), 28.0), (now - timedelta(minutes=15), 31.0)]
    with Session(postgres_engine) as db, db.begin():
        db.add_all([Station(device_id=device_id), Station(device_id="real-station")])
        db.add_all([
            Telemetry(device_id=device_id, timestamp=timestamp, water_level=water)
            for timestamp, water in existing
        ])

    with postgres_engine.connect() as connection:
        run_demo(connection, count=2, seconds=1)

    end = datetime.now(UTC)
    start = end - timedelta(hours=6)
    with Session(postgres_engine) as db, db.begin():
        profiles = load_demo_stations(db, 2)
        assert backfill_history(db, profiles, end) == 0
        assert db.scalar(select(Telemetry).where(Telemetry.device_id == "real-station")) is None
        assert db.scalar(select(Alert).where(Alert.timestamp < now)) is None
        device_ids = [profile.device_id for profile in profiles]

    bounds = {"start": start.isoformat(), "end": end.isoformat()}
    with TestClient(app, headers=admin_headers) as api:
        for demo_id in device_ids:
            response = api.get(f"/stations/{demo_id}/history", params=bounds)
            assert response.status_code == 200
            payload = response.json()
            readings = {
                datetime.fromisoformat(reading["timestamp"]): reading for reading in payload
            }
            dates = list(readings)
            assert len(dates) == len(payload)
            assert len(dates) >= 4300
            assert start <= dates[0] <= start + timedelta(seconds=10)
            assert end - timedelta(seconds=10) <= dates[-1] <= end
            assert all(timedelta(0) < right - left <= timedelta(seconds=15) for left, right in zip(dates, dates[1:]))
            if demo_id == device_id:
                assert [(timestamp, readings[timestamp]["water_level"]) for timestamp, _ in existing] == existing


def test_demo_batches_and_reset_are_consistent_on_postgresql(postgres_engine, monkeypatch):
    engine = postgres_engine
    now = datetime.now(UTC)
    credentials = {"username": "test-only", "password": "example-password"}
    password_hash = password_hasher.hash(credentials["password"])
    with Session(engine) as db, db.begin():
        profiles = load_demo_stations(db, 48)
        user = User(username=credentials["username"], password_hash=password_hash)
        db.add(user)
        db.flush()
        user_id = user.id
        db.add_all([
            WaterAlertRule(device_id=profile.device_id, watch_cm=1, warning_cm=100, danger_cm=200)
            for profile in profiles
        ])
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
    assert all(f"{table}: " in output for table in ("alerts", "stations", "telemetry", "water_alert_rules"))
    assert "preserves user accounts" in output and "users:" not in output and "unrelated" not in output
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

    monkeypatch.setattr("sys.argv", ["reset_db", "--confirm"])
    reset_db.main()
    with engine.connect() as connection:
        assert set(inspect(connection).get_table_names()) == {*Base.metadata.tables, "unrelated"}
        for model in (Alert, Station, Telemetry, WaterAlertRule):
            assert connection.scalar(select(func.count()).select_from(model)) == 0
        assert connection.execute(select(User.id, User.username, User.password_hash)).one() == (
            user_id, credentials["username"], password_hash,
        )
        assert connection.scalar(text("SELECT id FROM unrelated")) == 9
    with TestClient(app) as api:
        assert api.post("/auth/login", json=credentials).status_code == 200
