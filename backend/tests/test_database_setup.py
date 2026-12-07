import sys
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel
from app.db import init_db, seed_db
from app.models.tables import Alert, Station, Telemetry

NOW = datetime(2026, 12, 6, 1, tzinfo=UTC)
DEMO_IDS = {seed_db.ONLINE_ID, seed_db.OFFLINE_ID, seed_db.EMPTY_ID}


@pytest.fixture
def engine(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    monkeypatch.setattr(init_db, "get_engine", lambda: engine)
    monkeypatch.setattr(seed_db, "get_engine", lambda: engine)
    init_db.main()
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.mark.parametrize(("water_level", "rain_mm", "rain_rate"), [
    (0.0, 0.0, 0.0),
    (0.0, None, None),
    (None, 0.0, 0.0),
])
def test_telemetry_accepts_zero_and_nullable_measurements(engine, water_level, rain_mm, rain_rate):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="real-01"))
        db.flush()
        reading = Telemetry(
            device_id="real-01", timestamp=NOW, water_level=water_level, rain_mm=rain_mm, rain_rate=rain_rate,
        )
        db.add(reading)
        db.flush()
        assert reading.id > 0


@pytest.mark.parametrize(("water_level", "rain_mm", "rain_rate", "constraint"), [
    (None, None, None, "ck_telemetry_has_measurement"),
    (0.0, 0.0, None, "ck_telemetry_rain_pair"),
    (0.0, None, 0.0, "ck_telemetry_rain_pair"),
])
def test_telemetry_rejects_empty_readings_and_incomplete_rain(engine, water_level, rain_mm, rain_rate, constraint):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="real-01"))
        db.flush()
        with pytest.raises(IntegrityError, match=constraint), db.begin_nested():
            db.add(Telemetry(
                device_id="real-01", timestamp=NOW, water_level=water_level, rain_mm=rain_mm, rain_rate=rain_rate,
            ))


@pytest.mark.parametrize("field", ["water_level", "rain_mm", "rain_rate"])
@pytest.mark.parametrize("invalid", [-1.0, float("nan"), float("inf"), float("-inf")])
def test_telemetry_rejects_invalid_measurements(engine, field, invalid):
    # SQLite treats a bound NaN as NULL. Use a single sensor so the resulting
    # NULL still violates the nonempty or rain-pair check.
    measurements = {"water_level": 0.0} if field == "water_level" else {"rain_mm": 0.0, "rain_rate": 0.0}
    measurements[field] = invalid
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="real-01"))
        db.flush()
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(Telemetry(device_id="real-01", timestamp=NOW, **measurements))


@pytest.mark.parametrize("invalid", [-1.0, float("nan"), float("inf"), float("-inf")])
def test_alert_measurement_constraint(engine, invalid):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="real-01"))
        db.flush()
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(Alert(device_id="real-01", timestamp=NOW, level=AlertLevel.WATCH, water_level=invalid))


def test_telemetry_requires_existing_station_and_timestamp(engine):
    with Session(engine) as db, db.begin():
        with pytest.raises(IntegrityError, match="FOREIGN KEY"), db.begin_nested():
            db.add(Telemetry(device_id="missing", timestamp=NOW, water_level=0))
        db.add(Station(device_id="real-01"))
        db.flush()
        with pytest.raises(IntegrityError, match="timestamp"), db.begin_nested():
            db.add(Telemetry(device_id="real-01", water_level=0))


@pytest.mark.parametrize("model", [Station, Telemetry])
def test_negative_uptime_is_rejected(engine, model):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="real-01"))
        db.flush()
        invalid = {
            Station: Station(device_id="real-02", uptime_ms=-1),
            Telemetry: Telemetry(device_id="real-01", water_level=0, timestamp=NOW, uptime_ms=-1),
        }[model]
        with pytest.raises(IntegrityError, match="uptime_ms"), db.begin_nested():
            db.add(invalid)


def test_seed_is_repeatable_and_refresh_preserves_unmanaged_stations(engine, monkeypatch):
    clock = Mock(now=Mock(return_value=NOW))
    monkeypatch.setattr(seed_db, "datetime", clock)
    monkeypatch.setattr(sys, "argv", ["seed_db"])
    unmanaged = {"real-01", "demo-unmanaged"}
    with Session(engine) as db, db.begin():
        db.add_all(Station(device_id=device_id) for device_id in unmanaged)
        db.flush()
        for device_id in unmanaged:
            db.add_all([
                Telemetry(device_id=device_id, water_level=40.0, rain_mm=3.0, rain_rate=9.0, timestamp=NOW),
                Alert(device_id=device_id, level=AlertLevel.WATCH, water_level=40.0, timestamp=NOW),
            ])

    def snapshot(device_ids):
        with Session(engine) as db:
            return [
                db.execute(select(table).where(table.c.device_id.in_(device_ids)).order_by(*table.primary_key.columns))
                .all()
                for table in (Station.__table__, Telemetry.__table__, Alert.__table__)
            ]

    unmanaged_before = snapshot(unmanaged)
    seed_db.main()
    demo_before = snapshot(DEMO_IDS)
    assert [len(rows) for rows in demo_before] == [3, 16, 4]
    assert all(row.device_id != seed_db.EMPTY_ID for rows in demo_before[1:] for row in rows)
    stations, readings, _ = demo_before
    assert {row.device_id: row.mqtt_online for row in stations} == {
        seed_db.ONLINE_ID: True, seed_db.OFFLINE_ID: False, seed_db.EMPTY_ID: False,
    }
    assert any(row.water_level == row.rain_mm == row.rain_rate == 0 for row in readings)
    online = sorted((row for row in readings if row.device_id == seed_db.ONLINE_ID), key=lambda row: row.timestamp)
    offline = sorted((row for row in readings if row.device_id == seed_db.OFFLINE_ID), key=lambda row: row.timestamp)
    assert [(new.timestamp - old.timestamp).total_seconds() for old, new in pairwise(online)] == [
        5, 5, 5, 20, 5, 5, 5, 5, 5, 5, 5, 5,
    ]
    assert all(new.timestamp - old.timestamp == timedelta(seconds=5) for old, new in pairwise(offline))
    assert online[-1].water_level is None and online[-1].rain_mm is not None
    assert offline[-1].water_level is not None and offline[-1].rain_mm is offline[-1].rain_rate is None
    online_by_age = {int((online[-1].timestamp - row.timestamp).total_seconds()): row for row in online}
    # Four tips in total. By 5 s before seed the oldest tip has left the 60 s window.
    assert online_by_age[15].rain_mm == pytest.approx(3 * 0.2794)
    assert online_by_age[15].rain_rate == pytest.approx(3 * 0.2794 * 60)
    assert online_by_age[10].rain_mm is online_by_age[10].rain_rate is None
    assert online_by_age[5].rain_mm == pytest.approx(4 * 0.2794)
    assert online_by_age[5].rain_rate == pytest.approx(3 * 0.2794 * 60)
    assert online[-1].rain_mm == pytest.approx(4 * 0.2794)
    assert online[-1].rain_rate == pytest.approx(3 * 0.2794 * 60)

    clock.now.return_value = NOW + timedelta(minutes=10)
    seed_db.main()
    assert snapshot(DEMO_IDS) == demo_before

    monkeypatch.setattr(sys, "argv", ["seed_db", "--refresh"])
    seed_db.main()
    demo_after = snapshot(DEMO_IDS)
    assert [len(rows) for rows in demo_after] == [3, 16, 4]
    assert demo_after[0][0].last_heartbeat_at - demo_before[0][0].last_heartbeat_at == timedelta(minutes=10)
    assert snapshot(unmanaged) == unmanaged_before


def test_failed_refresh_rolls_back_demo_deletes(engine, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["seed_db"])
    seed_db.main()
    monkeypatch.setattr(sys, "argv", ["seed_db", "--refresh"])

    @event.listens_for(engine, "before_cursor_execute")
    def fail_telemetry_insert(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("INSERT INTO telemetry"):
            raise OperationalError(None, None, RuntimeError("simulated write failure"))

    with pytest.raises(SystemExit, match="Could not seed demo data"):
        seed_db.main()
    with Session(engine) as db:
        assert set(db.scalars(select(Station.device_id))) == DEMO_IDS
        assert len(db.scalars(select(Telemetry.id)).all()) == 16
        assert len(db.scalars(select(Alert.id)).all()) == 4
