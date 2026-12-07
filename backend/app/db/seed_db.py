"""Create fixed demo data for frontend development."""

import argparse
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel, RainSensorHealth, WaterSensorHealth
from app.db.session import get_engine
from app.models.tables import Alert, RainReading, Station, WaterLevelReading

ONLINE_ID = "demo-esp32-01"
OFFLINE_ID = "demo-esp32-02"
EMPTY_ID = "demo-esp32-03"


def seed_demo(db: Session, *, refresh: bool) -> int:
    now = datetime.now(UTC).replace(microsecond=0)
    samples = [
        Station(
            device_id=ONLINE_ID,
            mqtt_online=True,
            last_heartbeat_at=now,
            status_at=now,
            fw="0.1.0",
            uptime_ms=400_000,
            rssi=-55,
            water_sensor_status=WaterSensorHealth.HEALTHY,
            rain_sensor_status=RainSensorHealth.HEALTHY,
        ),
        Station(
            device_id=OFFLINE_ID,
            mqtt_online=False,
            last_heartbeat_at=now - timedelta(minutes=5),
            status_at=now - timedelta(minutes=4, seconds=50),
            fw="0.1.0",
            uptime_ms=650_000,
            rssi=-72,
            water_sensor_status=WaterSensorHealth.DEGRADED,
            rain_sensor_status=RainSensorHealth.ERROR,
        ),
        Station(device_id=EMPTY_ID),
    ]
    if refresh:
        device_ids = (ONLINE_ID, OFFLINE_ID, EMPTY_ID)
        for table in (Alert, WaterLevelReading, RainReading, Station):
            db.execute(delete(table).where(table.device_id.in_(device_ids)))

    new_stations = [station for station in samples if db.get(Station, station.device_id) is None]
    db.add_all(new_stations)
    db.flush()
    new_ids = {station.device_id for station in new_stations}

    # Offsets are seconds before seed time. Water samples arrive every 5 seconds.
    # Demo alert thresholds are 30, 50 and 80 cm.
    for device_id, seconds_ago, level, alert in [
        (ONLINE_ID, 15, 25.0, None),
        (ONLINE_ID, 10, 34.0, AlertLevel.WATCH),
        (ONLINE_ID, 5, 54.0, AlertLevel.WARNING),
        (ONLINE_ID, 0, 82.0, AlertLevel.DANGER),
        (OFFLINE_ID, 330, 26.0, None),
        (OFFLINE_ID, 325, 32.0, AlertLevel.WATCH),
        (OFFLINE_ID, 320, 28.0, None),
    ]:
        if device_id in new_ids:
            timestamp = now - timedelta(seconds=seconds_ago)
            db.add(WaterLevelReading(device_id=device_id, water_level=level, timestamp=timestamp))
            if alert is not None:
                db.add(Alert(device_id=device_id, level=alert, water_level=level, timestamp=timestamp))

    # Rain samples arrive every minute. Intensity reflects the increase in mm over that minute.
    for device_id, seconds_ago, rain_mm, rain_rate in [
        (ONLINE_ID, 132, 0.0, 0.0),
        (ONLINE_ID, 72, 0.28, 16.8),
        (ONLINE_ID, 12, 0.84, 33.6),
        (OFFLINE_ID, 418, 0.0, 0.0),
        (OFFLINE_ID, 358, 0.0, 0.0),
    ]:
        if device_id in new_ids:
            db.add(RainReading(
                device_id=device_id, rain_mm=rain_mm, rain_rate=rain_rate,
                timestamp=now - timedelta(seconds=seconds_ago),
            ))
    return len(new_stations)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Replace the three managed demo stations and their data.")
    args = parser.parse_args()

    try:
        with Session(get_engine()) as db, db.begin():
            inserted = seed_demo(db, refresh=args.refresh)
    except (RuntimeError, SQLAlchemyError):
        raise SystemExit("Could not seed demo data. Check DATABASE_URL and initialize the tables first.") from None
    print(f"Demo stations inserted: {inserted}.")


if __name__ == "__main__":
    main()
