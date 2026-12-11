from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel
from app.db import init_db
from app.models.tables import Alert, Base, Station, Telemetry, WaterAlertRule

NOW = datetime(2026, 12, 6, 1, tzinfo=UTC)


@pytest.fixture
def engine(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'constraints.db'}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    monkeypatch.setattr(init_db, "get_engine", lambda: engine)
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

def test_init_upgrades_unified_schema_and_preserves_telemetry(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'upgrade.db'}")
    monkeypatch.setattr(init_db, "get_engine", lambda: engine)
    try:
        older_tables = [table for table in Base.metadata.sorted_tables if table.name != "water_alert_rules"]
        Base.metadata.create_all(engine, tables=older_tables)
        with Session(engine) as db, db.begin():
            db.add(Station(device_id="real-01"))
            db.flush()
            db.add(Telemetry(device_id="real-01", timestamp=NOW, water_level=12.0))

        init_db.main()
        init_db.main()
        assert set(inspect(engine).get_table_names()) == {
            "stations", "telemetry", "alerts", "water_alert_rules", "users",
        }
        with Session(engine) as db:
            assert db.scalars(select(Telemetry)).one().water_level == 12.0
            assert db.get(Station, "real-01") is not None
    finally:
        engine.dispose()


def test_water_alert_rule_requires_station_and_defaults_to_below_threshold(engine):
    with Session(engine) as db, db.begin():
        with pytest.raises(IntegrityError, match="FOREIGN KEY"), db.begin_nested():
            db.add(WaterAlertRule(device_id="missing", threshold_cm=20))
        db.add(Station(device_id="real-01"))
        db.flush()
        rule = WaterAlertRule(device_id="real-01", threshold_cm=0)
        db.add(rule)
        db.flush()
        assert rule.threshold_cm == 0
        assert rule.above_threshold is False


@pytest.mark.parametrize("invalid", [-1.0, float("nan"), float("inf"), float("-inf")])
def test_water_alert_rule_rejects_invalid_threshold(engine, invalid):
    with Session(engine) as db, db.begin():
        db.add(Station(device_id="real-01"))
        db.flush()
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(WaterAlertRule(device_id="real-01", threshold_cm=invalid))
