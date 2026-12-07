import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel
from app.db import init_db, seed_db
from app.models.tables import Alert, RainReading, Station, WaterLevelReading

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


@pytest.mark.parametrize(("model", "field"), [
    (WaterLevelReading, "water_level"),
    (RainReading, "rain_mm"),
    (RainReading, "rain_rate"),
    (Alert, "water_level"),
])
@pytest.mark.parametrize("invalid", [-1.0, float("nan"), float("inf"), float("-inf")])
def test_measurement_constraints_reject_negative_and_non_finite_values(engine, model, field, invalid):
    values = {
        WaterLevelReading: {"water_level": 0.0},
        RainReading: {"rain_mm": 0.0, "rain_rate": 0.0},
        Alert: {"water_level": 0.0, "level": AlertLevel.WATCH},
    }[model]
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="real-01"))
        db.flush()
        db.add(model(device_id="real-01", timestamp=NOW, **values))
        db.flush()  # Zero is valid.
        values[field] = invalid
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(model(device_id="real-01", timestamp=NOW, **values))


@pytest.mark.parametrize("model", [Station, WaterLevelReading, RainReading])
def test_negative_uptime_is_rejected(engine, model):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="real-01"))
        db.flush()
        invalid = {
            Station: Station(device_id="real-02", uptime_ms=-1),
            WaterLevelReading: WaterLevelReading(device_id="real-01", water_level=0, timestamp=NOW, uptime_ms=-1),
            RainReading: RainReading(device_id="real-01", rain_mm=0, rain_rate=0, timestamp=NOW, uptime_ms=-1),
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
                WaterLevelReading(device_id=device_id, water_level=40.0, timestamp=NOW),
                RainReading(device_id=device_id, rain_mm=3.0, rain_rate=9.0, timestamp=NOW),
                Alert(device_id=device_id, level=AlertLevel.WATCH, water_level=40.0, timestamp=NOW),
            ])

    def snapshot(device_ids):
        with Session(engine) as db:
            return [
                db.execute(select(table).where(table.c.device_id.in_(device_ids)).order_by(*table.primary_key.columns))
                .all()
                for table in (Station.__table__, WaterLevelReading.__table__, RainReading.__table__, Alert.__table__)
            ]

    unmanaged_before = snapshot(unmanaged)
    seed_db.main()
    demo_before = snapshot(DEMO_IDS)
    assert [len(rows) for rows in demo_before] == [3, 7, 5, 4]
    assert all(row.device_id != seed_db.EMPTY_ID for rows in demo_before[1:] for row in rows)
    stations, water, rain, _ = demo_before
    assert {row.device_id: row.mqtt_online for row in stations} == {
        seed_db.ONLINE_ID: True, seed_db.OFFLINE_ID: False, seed_db.EMPTY_ID: False,
    }
    for device_id in (seed_db.ONLINE_ID, seed_db.OFFLINE_ID):
        water_rows = sorted((row for row in water if row.device_id == device_id), key=lambda row: row.timestamp)
        rain_rows = sorted((row for row in rain if row.device_id == device_id), key=lambda row: row.timestamp)
        for old, new in zip(water_rows, water_rows[1:]):
            assert new.timestamp - old.timestamp == timedelta(seconds=5)
        assert not {row.timestamp for row in water_rows} & {row.timestamp for row in rain_rows}
        for old, new in zip(rain_rows, rain_rows[1:]):
            assert new.timestamp - old.timestamp == timedelta(seconds=60)
            assert new.rain_rate == pytest.approx((new.rain_mm - old.rain_mm) * 60)
    assert any(row.rain_mm == row.rain_rate == 0 for row in rain)

    clock.now.return_value = NOW + timedelta(minutes=10)
    seed_db.main()
    assert snapshot(DEMO_IDS) == demo_before

    monkeypatch.setattr(sys, "argv", ["seed_db", "--refresh"])
    seed_db.main()
    demo_after = snapshot(DEMO_IDS)
    assert [len(rows) for rows in demo_after] == [3, 7, 5, 4]
    assert demo_after[0][0].last_heartbeat_at - demo_before[0][0].last_heartbeat_at == timedelta(minutes=10)
    assert snapshot(unmanaged) == unmanaged_before


def test_failed_refresh_rolls_back_demo_deletes(engine, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["seed_db"])
    seed_db.main()
    monkeypatch.setattr(sys, "argv", ["seed_db", "--refresh"])

    @event.listens_for(engine, "before_cursor_execute")
    def fail_station_insert(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("INSERT INTO stations"):
            raise OperationalError(None, None, RuntimeError("simulated write failure"))

    with pytest.raises(SystemExit, match="Could not seed demo data"):
        seed_db.main()
    with Session(engine) as db:
        assert set(db.scalars(select(Station.device_id))) == DEMO_IDS
        assert len(db.scalars(select(WaterLevelReading.id)).all()) == 7
        assert len(db.scalars(select(RainReading.id)).all()) == 5
        assert len(db.scalars(select(Alert.id)).all()) == 4
