from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core import config
from app.models.tables import Alert, Base, Station, Telemetry, WaterAlertRule
from app.services import ingestion
from app.services.ingestion import ingest_message
from app.services.stations import is_online

TOPIC = "ngapsense/station/telemetry"
NOW = datetime(2026, 12, 7, tzinfo=UTC)


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(ingestion, "datetime", SimpleNamespace(now=lambda tz: NOW))
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def test_ingestion_uses_topic_id_utc_receipt_and_nullable_readings(engine):
    payload = b'{"device_id":"ignored","timestamp":"ignored","water_level":null,"rain_mm":0,"rain_rate":0}'
    assert ingest_message(engine, TOPIC, payload) is None
    with Session(engine) as db:
        station = db.get_one(Station, "station")
        reading = db.scalars(select(Telemetry)).one()
        assert reading.device_id == "station"
        assert reading.timestamp.replace(tzinfo=UTC) == station.last_seen_at.replace(tzinfo=UTC) == NOW
        assert is_online(station, NOW)
        assert reading.water_level is None and reading.rain_mm == 0
        assert db.scalar(select(WaterAlertRule)) is None


def test_live_samples_update_seen_and_repeat_without_duplication_of_alerts(engine, monkeypatch):
    from datetime import timedelta

    payload = b'{"water_level":46,"rain_mm":0,"rain_rate":0}'
    assert ingest_message(engine, TOPIC, payload, retained=True) is None
    assert ingest_message(engine, TOPIC, payload).level == "danger"
    received = NOW + timedelta(seconds=5)
    monkeypatch.setattr(ingestion, "datetime", SimpleNamespace(now=lambda tz: received))
    assert ingest_message(engine, TOPIC, payload) is None
    with Session(engine) as db:
        assert db.get_one(Station, "station").last_seen_at.replace(tzinfo=UTC) == received
        assert len(db.scalars(select(Telemetry)).all()) == 2
        assert db.scalars(select(Alert.level)).all() == ["danger"]


def test_ignored_topics_and_bad_json_create_no_rows(engine, monkeypatch):
    monkeypatch.setattr(config, "MQTT_TOPIC_ROOT", "lab/ngapsense")
    for topic, payload in (
        ("ngapsense/station/telemetry", b"{}"),
        ("lab/ngapsense/station/status", b'{"online":true}'),
        ("lab/ngapsense/demo-esp32-1/telemetry", b"{}"),
        ("lab/ngapsense/station/telemetry", b"{"),
    ):
        assert ingest_message(engine, topic, payload) is None
    with Session(engine) as db:
        assert db.scalar(select(Station)) is None
    ingest_message(engine, "lab/ngapsense/station #2/telemetry", b'{"water_level":"0"}')
    with Session(engine) as db:
        assert db.scalars(select(Telemetry)).one().water_level == 0


def test_failed_insert_rolls_back_station_and_next_message_succeeds(engine):
    def fail_insert(*_):
        raise OperationalError(None, None, RuntimeError("test"))

    event.listen(Telemetry, "before_insert", fail_insert)
    try:
        assert ingest_message(engine, TOPIC, b'{"water_level":35}') is None
    finally:
        event.remove(Telemetry, "before_insert", fail_insert)
    with Session(engine) as db:
        assert db.scalar(select(Station)) is None
        assert db.scalar(select(Alert)) is None
    assert ingest_message(engine, TOPIC, b'{"water_level":35}').level == "warning"
