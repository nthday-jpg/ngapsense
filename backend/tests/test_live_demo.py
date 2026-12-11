from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import DEMO_PREFIX
from app.db.live_demo import DemoStation, load_demo_stations, write_samples
from app.models.tables import Alert, Base, Station, Telemetry, WaterAlertRule

DEMO = "demo-esp32-0123456789"
OTHER = "esp32-abcdef1234"


@pytest.fixture
def engine():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def test_live_demo_reuses_its_stations_and_appends_without_touching_other_stations(engine):
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        db.add_all([Station(device_id=DEMO), Station(device_id=OTHER)])
        db.add(Telemetry(device_id=DEMO, timestamp=now, water_level=29.0, rain_mm=18.0, rain_rate=0.0, uptime_ms=50000))

    with Session(engine) as db, db.begin():
        profiles = load_demo_stations(db, 2)
        new_id = profiles[1].device_id
        assert profiles[0].device_id == DEMO
        assert new_id.startswith(DEMO_PREFIX) and new_id not in {DEMO, OTHER}

    next_tick = now + timedelta(seconds=5)
    with Session(engine) as db, db.begin():
        write_samples(db, profiles, next_tick, heartbeat=True)
    with Session(engine) as db, db.begin():
        write_samples(db, profiles, next_tick + timedelta(seconds=5), heartbeat=False)

    with Session(engine) as db:
        records = db.scalars(select(Telemetry).where(Telemetry.device_id == DEMO).order_by(Telemetry.id)).all()
        assert [row.uptime_ms for row in records] == [50000, 55000, 60000]
        assert 18.0 <= records[1].rain_mm <= records[2].rain_mm
        assert all(row.water_level >= 0 and row.rain_rate >= 0 for row in records)
        demo = db.get_one(Station, DEMO)
        assert demo.mqtt_online and demo.last_heartbeat_at.replace(tzinfo=UTC) == next_tick
        assert db.get_one(Station, new_id).mqtt_online
        assert not db.get_one(Station, OTHER).mqtt_online
        assert db.scalar(select(Telemetry).where(Telemetry.device_id == OTHER)) is None


def test_live_demo_uses_shared_alert_rule_and_rolls_back_with_telemetry(engine):
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        db.add(Station(device_id=DEMO))
        db.add(Station(device_id=OTHER))
        db.add_all([
            WaterAlertRule(device_id=DEMO, threshold_cm=0),
            WaterAlertRule(device_id=OTHER, threshold_cm=0),
        ])
        profiles = load_demo_stations(db, 1)

    def fail_alert_insert(*_args):
        raise OperationalError(None, None, RuntimeError("simulated alert write failure"))

    event.listen(Alert, "before_insert", fail_alert_insert)
    try:
        with pytest.raises(OperationalError), Session(engine) as db, db.begin():
            write_samples(db, profiles, now, heartbeat=True)
    finally:
        event.remove(Alert, "before_insert", fail_alert_insert)

    with Session(engine) as db:
        assert db.scalar(select(Telemetry)) is None
        assert not db.get_one(WaterAlertRule, DEMO).above_threshold
        assert not db.get_one(Station, DEMO).mqtt_online

    for tick in range(2):
        with Session(engine) as db, db.begin():
            write_samples(db, profiles, now + timedelta(seconds=5 * tick), heartbeat=True)
    with Session(engine) as db:
        assert db.scalars(select(Alert.device_id)).all() == [DEMO]
        assert db.scalars(select(Telemetry.device_id)).all() == [DEMO, DEMO]
        assert db.get_one(WaterAlertRule, DEMO).above_threshold
        assert not db.get_one(WaterAlertRule, OTHER).above_threshold

    with pytest.raises(RuntimeError, match="outside the demo namespace"), Session(engine) as db, db.begin():
        write_samples(db, [DemoStation(OTHER, None)], now, heartbeat=True)
    with Session(engine) as db:
        assert not db.get_one(Station, OTHER).mqtt_online
        assert db.scalar(select(Telemetry).where(Telemetry.device_id == OTHER)) is None


def test_live_demo_does_not_take_over_a_still_active_station(engine):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id=DEMO, mqtt_online=True, last_heartbeat_at=datetime.now(UTC)))

    with Session(engine) as db, db.begin():
        with pytest.raises(RuntimeError, match="active heartbeat"):
            load_demo_stations(db, 2)
        assert db.scalars(select(Station.device_id)).all() == [DEMO]
