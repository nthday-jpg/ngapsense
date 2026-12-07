"""Create fixed demo data for frontend development."""

import argparse
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel, RainSensorHealth, WaterSensorHealth
from app.db.session import get_engine
from app.models.tables import Alert, Station, Telemetry

ONLINE_ID = "demo-esp32-01"
OFFLINE_ID = "demo-esp32-02"
EMPTY_ID = "demo-esp32-03"
TELEMETRY_SECONDS = 5
RAIN_WINDOW_SECONDS = 60
RAIN_MM_PER_TIP = 0.2794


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
            water_sensor_status=WaterSensorHealth.DEGRADED,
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
        Station(
            device_id=EMPTY_ID,
            mqtt_online=False,
            last_heartbeat_at=None,
            status_at=None,
            fw=None,
            uptime_ms=None,
            rssi=None,
            water_sensor_status=None,
            rain_sensor_status=None,
        ),
    ]
    if refresh:
        device_ids = (ONLINE_ID, OFFLINE_ID, EMPTY_ID)
        # Serialize refreshes before replacing child rows for existing demo stations.
        db.scalars(
            select(Station.device_id)
            .where(Station.device_id.in_(device_ids))
            .order_by(Station.device_id)
            .with_for_update()
        ).all()
        for model in (Alert, Telemetry):
            db.execute(delete(model).where(model.device_id.in_(device_ids)))
        # Reset demo station metadata in place so existing foreign keys stay valid.
        selected = [db.merge(station) for station in samples]
    else:
        selected = [station for station in samples if db.get(Station, station.device_id) is None]
        db.add_all(selected)
    db.flush()

    # Offsets are seconds before seed time. Each tip adds one bucket to the total.
    online_levels = (0, 0, 2, 3, 5, 7, 9, 12, 15, 17, 20, 22, 34, 54, 82, None)
    offline_levels = (26, 32, 28)
    rssi_by_id = {station.device_id: station.rssi for station in selected}
    for device_id, start_age, levels, tip_ages, rain_missing_at, alerts_at in [
        (ONLINE_ID, 75, online_levels, (65, 59, 19, 9), 10,
         {15: AlertLevel.WATCH, 10: AlertLevel.WARNING, 5: AlertLevel.DANGER}),
        (OFFLINE_ID, 330, offline_levels, (), 320, {325: AlertLevel.WATCH}),
    ]:
        if device_id not in rssi_by_id:
            continue
        for index, water_level in enumerate(levels):
            age = start_age - index * TELEMETRY_SECONDS
            if device_id == ONLINE_ID and age in (55, 50, 45):
                continue  # A 20-second gap between recorded telemetry messages.
            timestamp = now - timedelta(seconds=age)
            rain_mm = rain_rate = None
            if age != rain_missing_at:
                rain_mm = RAIN_MM_PER_TIP * sum(tip >= age for tip in tip_ages)
                recent_tips = sum(age <= tip < age + RAIN_WINDOW_SECONDS for tip in tip_ages)
                rain_rate = RAIN_MM_PER_TIP * recent_tips * (3600 / RAIN_WINDOW_SECONDS)
            db.add(Telemetry(
                device_id=device_id, timestamp=timestamp, water_level=water_level,
                rain_mm=rain_mm, rain_rate=rain_rate, rssi=rssi_by_id[device_id],
            ))
            if age in alerts_at:
                db.add(Alert(device_id=device_id, level=alerts_at[age], water_level=water_level, timestamp=timestamp))
    return len(selected)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Replace the three managed demo stations and their data.")
    args = parser.parse_args()

    try:
        with Session(get_engine()) as db, db.begin():
            seeded = seed_demo(db, refresh=args.refresh)
    except (RuntimeError, SQLAlchemyError):
        raise SystemExit("Could not seed demo data. Check DATABASE_URL and initialize the tables first.") from None
    print(f"Demo stations seeded: {seeded}.")


if __name__ == "__main__":
    main()
