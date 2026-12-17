"""Opt-in checks with a fresh PostgreSQL cluster bound to loopback."""

import json
import os
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.api.auth import password_hasher
from app.core import config
from app.db import init_db, live_demo
from app.db.live_demo import DEMO_IDS, HISTORY_SAMPLES, seed_history
from app.db.session import get_chatbot_engine, get_engine
from app.main import app
from app.models.tables import Alert, Station, Telemetry, User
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
    monkeypatch.setattr(config, "DATABASE_URL", url.render_as_string(hide_password=False))
    return get_engine()


@pytest.fixture
def postgres_engine(empty_postgres_engine):
    engine = empty_postgres_engine
    init_db.main()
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
    monkeypatch.setattr(config, "CHATBOT_DATABASE_URL", dsn)
    return dsn


def test_chat_executes_with_dedicated_role_and_sends_bounded_data(
    chatbot_database, chatbot_inference,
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
    question = "Liệt kê số đo tại trạm station-a."

    def respond(**request):
        content = request["messages"][-1]["content"]
        if content == question:
            assert "public.telemetry" in request["messages"][0]["content"]
            return json.dumps({"sql": sql, "message": ""})
        data = json.loads(content)
        assert get_chatbot_engine().pool.checkedout() == 0
        assert data["question"] == question and data["sql"] == sql and data["truncated"] is True
        assert data["columns"] == ["device_id", "cm", "timestamp"]
        assert len(data["rows"]) == 50
        assert data["rows"][0] == ["station-a", None, "2026-12-07 00:00:01+00:00"]
        assert data["rows"][1] == ["station-a", "0", "2026-12-07 00:00:02+00:00"]
        return "Có 50 dòng được hiển thị. Dòng đầu thiếu số đo mực nước."

    chatbot_inference.side_effect = respond
    with TestClient(app) as client:
        response = client.post("/chat", json={"message": question})
    assert response.status_code == 200
    assert response.json() == {"answer": "Có 50 dòng được hiển thị. Dòng đầu thiếu số đo mực nước."}
    assert chatbot_inference.call_count == 2


def test_chat_postgresql_denies_writes_and_private_data(chatbot_database):
    for sql in (
        "UPDATE public.stations SET watch_cm = 100",
        "SELECT password_hash FROM public.users",
        "SELECT email FROM public.users",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(chatbot_database) as connection:
            connection.execute(sql)

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction), psycopg.connect(chatbot_database) as connection:
        connection.read_only = True
        connection.execute("CREATE TEMP TABLE denied (id integer)")

    assert chatbot.read_query(
        "SELECT current_user, current_setting('transaction_read_only'), current_setting('statement_timeout')"
    )["rows"] == [
        ["ngapsense_chatbot", "on", "3s"],
    ]


def test_chat_sql_failure_and_timeout_keep_other_routes_available(chatbot_database, chatbot_inference):
    with TestClient(app) as client:
        for sql in (
            "SELECT missing_column FROM public.telemetry",
            "SELECT 1; SELECT 2",
            "WITH changed AS (UPDATE public.stations SET watch_cm = 100 RETURNING *) SELECT * FROM changed",
            "SELECT pg_sleep(4)",
        ):
            chatbot_inference.reset_mock()
            chatbot_inference.return_value = json.dumps({"sql": sql, "message": ""})
            response = client.post("/chat", json={"message": "Mực nước?"})
            assert response.status_code == 200 and set(response.json()) == {"answer"}
            assert response.json()["answer"].startswith("Không thực hiện")
            assert sql not in response.text
            assert chatbot_inference.call_count == 1
        dashboard_response = client.get("/dashboard")
        assert dashboard_response.status_code == 200
        assert dashboard_response.json()["stations"][0]["device_id"] == "station-a"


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
        assert api.get("/dashboard").json() == {"stations": [], "alerts": []}
    with Session(postgres_engine) as db:
        assert db.scalars(select(User.username)).all() == ["admin"]


def test_fresh_schema_and_live_demo_feed_history(postgres_engine, monkeypatch):
    assert set(inspect(postgres_engine).get_table_names()) == {"stations", "telemetry", "alerts", "users"}
    with Session(postgres_engine) as db, db.begin():
        db.add(Station(device_id="physical"))
    now = datetime.now(UTC)
    seed_history(postgres_engine, DEMO_IDS[:1], now)
    seed_history(postgres_engine, DEMO_IDS[:1], now + timedelta(minutes=1))
    with Session(postgres_engine) as db:
        assert db.scalar(select(func.count(Telemetry.id))) == HISTORY_SAMPLES
        assert list(db.scalars(select(Alert.level)))
    monkeypatch.setattr(live_demo, "sleep", lambda _: None)
    monkeypatch.setattr(live_demo, "monotonic", iter((0, 0, 0.1, 1)).__next__)
    live_demo.run_demo(postgres_engine, DEMO_IDS[:1], seconds=1)
    with TestClient(app) as api:
        data = api.get("/dashboard").json()
        demo, physical = data["stations"]
        assert demo["online"] and not physical["online"]
        assert demo["reading"]["rain_delta_mm"] is not None and demo["reading"]["uptime_ms"] > 0
        assert demo["reading"]["uptime_ms"] == (HISTORY_SAMPLES + 1) * 5000
        history = api.get(f"/stations/{DEMO_IDS[0]}/history", params={
            "start": now - timedelta(minutes=65),
            "end": now,
        }).json()
        assert len(history) == 65 * 60 // 5
        assert sum(row["rain_delta_mm"] for row in history) > 0


def test_migration_preserves_legacy_data_roles_and_new_ingestion(empty_postgres_engine):
    engine = empty_postgres_engine
    credentials = {"username": "legacy", "password": "legacy-password"}
    with engine.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE stations (
                device_id varchar PRIMARY KEY, last_seen_at timestamptz,
                status_at timestamptz, fw varchar, uptime_ms bigint CHECK (uptime_ms >= 0), rssi integer,
                water_sensor_status varchar, rain_sensor_status varchar
            );
            CREATE TABLE water_alert_rules (
                device_id varchar PRIMARY KEY REFERENCES stations(device_id),
                watch_cm double precision, warning_cm double precision, danger_cm double precision,
                current_level integer
            );
            CREATE TABLE telemetry (
                id bigserial PRIMARY KEY, device_id varchar REFERENCES stations(device_id),
                timestamp timestamptz, water_level double precision, rain_mm double precision,
                rain_rate double precision, rssi integer, uptime_ms bigint
            );
            CREATE TABLE alerts (
                id serial PRIMARY KEY, device_id varchar REFERENCES stations(device_id),
                timestamp timestamptz, water_level double precision,
                level varchar NOT NULL CONSTRAINT ck_alerts_level CHECK (level IN ('watch', 'warning', 'danger'))
            );
            CREATE INDEX ix_alerts_device_timestamp ON alerts (device_id, timestamp, id);
            CREATE TABLE users (
                id serial PRIMARY KEY, username varchar UNIQUE, password_hash varchar, email varchar
            );
            INSERT INTO stations (device_id, last_seen_at, fw, uptime_ms, rssi, rain_sensor_status)
                VALUES ('legacy', now(), 'legacy-firmware', 5000, -55, 'HEALTHY');
            INSERT INTO stations (device_id) VALUES ('empty');
            INSERT INTO water_alert_rules VALUES ('legacy', 15, 35, 50, 2);
            INSERT INTO telemetry (device_id, timestamp, water_level, rain_mm, rssi, uptime_ms)
                VALUES ('legacy', '2026-12-01 00:00:00Z', 36, 10.5, -55, 3000000000);
            INSERT INTO alerts (device_id, timestamp, water_level, level)
                VALUES ('legacy', '2026-12-01 00:00:00Z', 36, 'warning');
        """, execution_options={"no_parameters": True})
        conn.execute(text("INSERT INTO users (username, password_hash, email) VALUES (:name, :hash, :email)"), {
            "name": credentials["username"], "hash": password_hasher.hash(credentials["password"]),
            "email": "legacy@example.com",
        })

    readme = Path(__file__).resolve().parents[2] / "README.md"
    migration = readme.read_text(encoding="utf-8").split("```sql", 1)[1].split("```", 1)[0]
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(migration, execution_options={"no_parameters": True})
    install_chatbot_role(engine)
    assert set(inspect(engine).get_table_names()) == {"stations", "telemetry", "alerts", "users"}
    assert {column["name"] for column in inspect(engine).get_columns("stations")} == {
        "device_id", "watch_cm", "warning_cm", "danger_cm", "current_level",
    }
    with Session(engine) as db:
        reading = db.get_one(Telemetry, 1)
        assert (reading.water_level, reading.rain_mm, reading.rain_delta_mm, reading.uptime_ms) == (36, 10.5, None, 3_000_000_000)
        assert db.get_one(Alert, 1).level == 2

    change = ingest_message(engine, "ngapsense/legacy/telemetry", b'{"water_level":55,"rain_delta_mm":0.2794}')
    assert change.level == 3 and change.crossed_threshold_cm == 50
    with TestClient(app) as api:
        assert api.post("/auth/login", json=credentials).json()["email"] == "legacy@example.com"
        empty, legacy = api.get("/dashboard").json()["stations"]
        assert not empty["online"] and empty["watch_cm"] == 10
        assert legacy["online"] and legacy["current_level"] == 3 and legacy["watch_cm"] == 15
        assert legacy["reading"]["rain_delta_mm"] == pytest.approx(0.2794)
    with Session(engine) as db:
        assert db.get_one(Telemetry, 2).water_level == 55
