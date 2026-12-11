import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import MqttConfig
from app.models.tables import Alert, Base, Station, Telemetry
from app.schemas.mqtt import MAX_PAYLOAD_BYTES
from app.services import stations
from app.services.ingestion import ingest_message

DEVICE = "esp32-test"
RECEIVED = datetime(2026, 12, 8, tzinfo=UTC)
SETTINGS = MqttConfig(topic_root="lab/ngapsense")
PREFIX = f"lab/ngapsense/{DEVICE}"
READING = dict(device_id=DEVICE, water_level=25.4, rain_mm=12.57, rain_rate=16.76, rssi=-55, uptime_ms=120000)
HEARTBEAT = dict(
    device_id=DEVICE, online=True, fw="0.1.0", uptime_ms=120000, rssi=-55,
    sensors={"water_level": "HEALTHY", "rain": "HEALTHY"},
)


@pytest.fixture
def engine():
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys = ON")
        Base.metadata.create_all(connection)
    yield engine
    engine.dispose()


def send(engine, payload, *, topic=f"{PREFIX}/telemetry", retained=False, at=RECEIVED):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    ingest_message(engine, SETTINGS, topic, raw, retained=retained, received_at=at)


@pytest.mark.parametrize("changes", [
    {}, {"water_level": None}, {"rain_mm": None, "rain_rate": None},
    {"water_level": 0, "rain_mm": 0, "rain_rate": 0, "rssi": -(2**31), "uptime_ms": 2**63 - 1},
    {"water_level": 1e300, "rssi": None, "uptime_ms": None},
])
def test_valid_telemetry_creates_station_and_one_record(engine, changes):
    expected = READING | changes
    send(engine, expected)
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert station.mqtt_online is False
        assert station.last_heartbeat_at is station.status_at is station.rssi is station.uptime_ms is None
        assert station.water_sensor_status is station.rain_sensor_status is None
        record = db.scalars(select(Telemetry)).one()
        assert record.timestamp.replace(tzinfo=UTC) == RECEIVED
        assert {key: getattr(record, key) for key in expected} == expected
        assert db.scalar(select(Alert)) is None


@pytest.mark.parametrize("changes", [
    {"water_level": None, "rain_mm": None, "rain_rate": None}, {"rain_rate": None}, {"rain_mm": None},
    {"water_level": -1}, {"rain_rate": -1}, {"water_level": float("nan")}, {"rain_mm": float("inf")},
    {"water_level": float("-inf")}, {"water_level": 10**400}, {"rain_mm": True}, {"water_level": "25.4"},
    {"rssi": -(2**31) - 1}, {"rssi": 2**31}, {"uptime_ms": 2**63}, {"uptime_ms": -1},
    {"rssi": 1.0}, {"uptime_ms": True}, {"uptime_ms": "1"}, {"device_id": "another-device"}, {"device_id": None},
])
def test_invalid_telemetry_is_rejected_without_station_creation(engine, changes):
    send(engine, READING | changes)
    with Session(engine) as db:
        assert db.scalar(select(Station)) is db.scalar(select(Telemetry)) is None


@pytest.mark.parametrize("payload", [
    b"{", b"[]", b"true", b"null", b'"\xff"', b" " * (MAX_PAYLOAD_BYTES + 1),
    b"[" * 2000 + b"]" * 2000,
    json.dumps(READING).encode().replace(b"25.4", b"1e400"),
    {key: value for key, value in READING.items() if key != "water_level"},
    {key: value for key, value in READING.items() if key != "rain_mm"},
    {key: value for key, value in READING.items() if key != "rain_rate"},
])
def test_invalid_json_and_missing_measurements_do_not_create_station(engine, payload):
    send(engine, payload)
    with Session(engine) as db:
        assert db.scalar(select(Station)) is None


def test_duplicate_json_keys_use_the_last_value(engine):
    send(engine, b'{"water_level":25,"water_level":90,"rain_mm":0,"rain_rate":0}')
    send(engine, b'{"online":true,"sensors":{"rain":"HEALTHY","rain":"ERROR"}}', topic=f"{PREFIX}/status")
    with Session(engine) as db:
        assert db.get_one(Station, DEVICE).rain_sensor_status == "ERROR"
        assert db.scalars(select(Telemetry)).one().water_level == 90


def test_unknown_metadata_does_not_override_known_fields(engine):
    send(engine, READING | {"timestamp": "ignored", "metadata": {"label": "lab"}})
    send(engine, HEARTBEAT | {
        "mqtt_online": False,
        "sensors": HEARTBEAT["sensors"] | {"battery": "future_state"},
    }, topic=f"{PREFIX}/status")
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert station.mqtt_online is True and station.rain_sensor_status == "HEALTHY"
        record = db.scalars(select(Telemetry)).one()
        assert record.timestamp.replace(tzinfo=UTC) == RECEIVED and record.water_level == READING["water_level"]


@pytest.mark.parametrize("topic", [
    "ngapsense/esp32-test/telemetry", "lab/ngapsense/../status", "lab/ngapsense/bad id/status",
    f"lab/ngapsense/{'x' * 129}/status", "lab/ngapsense/nested/station/status",
    f"{PREFIX}/telemetry/extra", f"{PREFIX}/alert", f"{PREFIX}/cmd/ack", "lab/ngapsense//status",
])
def test_unsubscribed_or_malformed_topics_are_ignored(engine, topic):
    send(engine, {"online": True} if topic.endswith("/status") else READING, topic=topic)
    with Session(engine) as db:
        assert db.scalar(select(Station)) is None


def test_multiple_unknown_devices_are_discovered_and_kept_separate(engine):
    other = "station-02"
    send(engine, {"online": True}, topic=f"lab/ngapsense/{other}/status")
    second_reading = {field: value for field, value in READING.items() if field != "device_id"}
    send(engine, second_reading | {"water_level": 40}, topic=f"lab/ngapsense/{other}/telemetry")
    send(engine, READING)
    with Session(engine) as db:
        assert {station.device_id: station.mqtt_online for station in db.scalars(select(Station))} == {
            DEVICE: False, other: True,
        }
        assert dict(db.execute(select(Telemetry.device_id, Telemetry.water_level)).all()) == {
            DEVICE: 25.4, other: 40,
        }


def test_retained_telemetry_is_ignored_but_identical_live_messages_are_saved(engine):
    send(engine, READING, retained=True)
    with Session(engine) as db:
        assert db.scalar(select(Station)) is None
    send(engine, READING)
    send(engine, READING)
    with Session(engine) as db:
        assert len(db.scalars(select(Telemetry)).all()) == 2
        assert len(db.scalars(select(Station)).all()) == 1


def test_failed_insert_rolls_back_new_station_and_next_message_succeeds(engine, caplog):
    def fail_insert(*_args):
        raise OperationalError("private-query", {}, OSError("private-message"))

    event.listen(Telemetry, "before_insert", fail_insert)
    try:
        send(engine, READING)
    finally:
        event.remove(Telemetry, "before_insert", fail_insert)
    with Session(engine) as db:
        assert db.scalar(select(Station)) is db.scalar(select(Telemetry)) is None
    assert "OperationalError" in caplog.text and "private-" not in caplog.text
    send(engine, READING)
    with Session(engine) as db:
        assert db.scalars(select(Telemetry)).one().device_id == DEVICE


@pytest.mark.parametrize("changes", [
    {"online": 1}, {"online": "true"}, {"device_id": "other"}, {"device_id": None},
    {"fw": 1}, {"fw": "embedded\x00nul"}, {"fw": "\ud800"},
    {"uptime_ms": 2**63}, {"rssi": 2**31},
    {"sensors": []}, {"sensors": {"water_level": "healthy"}},
    {"sensors": {"water_level": False}}, {"sensors": {"rain": "DEGRADED"}},
])
def test_invalid_status_is_rejected_before_creating_station(engine, changes):
    send(engine, HEARTBEAT | changes, topic=f"{PREFIX}/status")
    with Session(engine) as db:
        assert db.scalar(select(Station)) is None


def test_status_requires_online(engine):
    send(engine, {"fw": "0.1.0"}, topic=f"{PREFIX}/status")
    with Session(engine) as db:
        assert db.scalar(select(Station)) is None


def test_null_status_metadata_preserves_values_and_live_heartbeat(engine):
    topic = f"{PREFIX}/status"
    send(engine, HEARTBEAT, topic=topic)
    later = RECEIVED + timedelta(seconds=30)
    send(engine, {"online": True, "fw": None, "rssi": None, "uptime_ms": None, "sensors": None},
         topic=topic, at=later)
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert station.last_heartbeat_at == later.replace(tzinfo=None)
        assert (station.fw, station.rssi, station.uptime_ms) == ("0.1.0", -55, 120000)
        assert station.rain_sensor_status == station.water_sensor_status == "HEALTHY"

    send(engine, {"online": False, "sensors": {"water_level": None, "rain": "ERROR"}}, topic=topic)
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert not station.mqtt_online
        assert station.last_heartbeat_at == later.replace(tzinfo=None)
        assert (station.water_sensor_status, station.rain_sensor_status) == ("HEALTHY", "ERROR")


@pytest.mark.parametrize("retained", [False, True])
def test_last_will_preserves_heartbeat_metadata_and_telemetry(engine, retained):
    topic = f"{PREFIX}/status"
    send(engine, HEARTBEAT, topic=topic)
    later = RECEIVED + timedelta(seconds=20)
    send(engine, {"online": False}, topic=topic, retained=retained, at=later)
    send(engine, READING, at=later)
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert station.mqtt_online is False
        assert station.last_heartbeat_at == RECEIVED.replace(tzinfo=None)
        assert station.status_at == (RECEIVED if retained else later).replace(tzinfo=None)
        assert (station.fw, station.rssi, station.uptime_ms) == ("0.1.0", -55, 120000)
        assert station.water_sensor_status == station.rain_sensor_status == "HEALTHY"
        assert db.scalars(select(Telemetry)).one().device_id == DEVICE


def test_online_replay_can_create_station_and_fill_missing_metadata_without_time(engine):
    topic = f"{PREFIX}/status"
    send(engine, {"online": True, "fw": "old"}, topic=topic, retained=True)
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert station.fw == "old"
        assert station.mqtt_online is False
        assert station.status_at is station.last_heartbeat_at is None
    send(engine, {"online": True, "fw": "live"}, topic=topic)
    send(engine, HEARTBEAT | {"fw": "old"}, topic=topic, retained=True, at=RECEIVED + timedelta(seconds=120))
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert (station.fw, station.rssi) == ("live", -55)
        assert station.last_heartbeat_at == station.status_at == RECEIVED.replace(tzinfo=None)


def test_live_status_renews_heartbeat_and_retained_replay_cannot_restore_offline(engine, monkeypatch):
    topic = f"{PREFIX}/status"
    send(engine, {"online": True, "fw": "0.1.0"}, topic=topic)
    second = RECEIVED + timedelta(seconds=30)
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert station.mqtt_online is True
        assert station.last_heartbeat_at == station.status_at == RECEIVED.replace(tzinfo=None)
    send(engine, HEARTBEAT, topic=topic, at=second)
    send(engine, {"online": True, "sensors": {"water_level": "DEGRADED"}}, topic=topic, at=second)
    send(engine, READING | {"rssi": -33}, at=second + timedelta(seconds=60))
    send(engine, HEARTBEAT, topic=topic, retained=True, at=second + timedelta(seconds=80))

    class Clock(datetime):
        now_value = second + timedelta(seconds=89)

        @classmethod
        def now(cls, tz=None):
            return cls.now_value.astimezone(tz)

    monkeypatch.setattr(stations, "datetime", Clock)
    with Session(engine) as db:
        assert db.scalar(select(stations._current_online())) is True
        Clock.now_value += timedelta(seconds=1)
        assert db.scalar(select(stations._current_online())) is False

    send(engine, {"online": False}, topic=topic, at=Clock.now_value)
    send(engine, HEARTBEAT | {"fw": "stale", "rssi": -10}, topic=topic, retained=True, at=Clock.now_value)
    with Session(engine) as db:
        station = db.get_one(Station, DEVICE)
        assert station.mqtt_online is False
        assert station.status_at == Clock.now_value.replace(tzinfo=None)
        assert station.last_heartbeat_at == second.replace(tzinfo=None)
        assert (station.fw, station.rssi, station.uptime_ms) == ("0.1.0", -55, 120000)
        assert (station.water_sensor_status, station.rain_sensor_status) == ("DEGRADED", "HEALTHY")
