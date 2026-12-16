from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.tables import Base, Station, Telemetry, WaterAlertRule


@pytest.fixture
def engine():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys = ON")

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.mark.parametrize(("water", "rain"), [(0, None), (None, 0), (None, None)])
def test_missing_measurements_are_distinct_from_zero(engine, water, rain):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="station"))
        db.flush()
        db.add(Telemetry(device_id="station", timestamp=datetime.now(UTC), water_level=water, rain_mm=rain))
    with Session(engine) as db:
        reading = db.scalars(select(Telemetry)).one()
        assert (reading.water_level, reading.rain_mm) == (water, rain)


def test_telemetry_requires_station(engine):
    with pytest.raises(IntegrityError), Session(engine) as db, db.begin():
        db.add(Telemetry(device_id="missing", timestamp=datetime.now(UTC)))


def test_threshold_constraints_and_defaults(engine):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="station"))
        db.flush()
        db.add(WaterAlertRule(device_id="station"))
    with Session(engine) as db:
        rule = db.get_one(WaterAlertRule, "station")
        assert (rule.watch_cm, rule.warning_cm, rule.danger_cm, rule.current_level) == (10, 30, 45, 0)
        rule.warning_cm = rule.watch_cm
        with pytest.raises(IntegrityError):
            db.commit()
