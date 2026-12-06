"""Insert demo stations and readings into an initialized PostgreSQL database."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel, RainSensorHealth, WaterSensorHealth
from app.db.session import get_engine
from app.models.tables import Alert, RainReading, Station, WaterLevelReading

RAIN_MM_PER_TIP = 0.2794


def seed_station(
    db: Session,
    station: Station,
    last_reading_at: datetime,
    water_levels: list[float],
    tip_seconds: tuple[int, ...],
    alert_samples: dict[int, AlertLevel],
) -> bool:
    # Claim the device ID before writing children, including when two runs overlap.
    statement = (
        insert(Station)
        .values(
            device_id=station.device_id,
            mqtt_online=station.mqtt_online,
            last_heartbeat_at=station.last_heartbeat_at,
            status_at=station.status_at,
            fw=station.fw,
            uptime_ms=station.uptime_ms,
            rssi=station.rssi,
            water_sensor_status=station.water_sensor_status,
            rain_sensor_status=station.rain_sensor_status,
        )
        .on_conflict_do_nothing(index_elements=[Station.device_id])
        .returning(Station.device_id)
    )
    if db.scalar(statement) is None:
        return False

    # Interpolate 30-second water levels for a sensor that reports every 5 seconds.
    duration = (len(water_levels) - 1) * 30
    started_at = last_reading_at - timedelta(seconds=duration)
    for elapsed in range(0, duration + 1, 5):
        segment = min(elapsed // 30, len(water_levels) - 2)
        fraction = (elapsed - segment * 30) / 30
        level = round(water_levels[segment] + fraction * (water_levels[segment + 1] - water_levels[segment]), 2)
        timestamp = started_at + timedelta(seconds=elapsed)
        db.add(
            WaterLevelReading(
                device_id=station.device_id,
                water_level=level,
                rssi=station.rssi,
                uptime_ms=station.uptime_ms - (duration - elapsed) * 1000,
                timestamp=timestamp,
            )
        )
        if elapsed in alert_samples:
            db.add(
                Alert(device_id=station.device_id, level=alert_samples[elapsed], water_level=level, timestamp=timestamp)
            )

    # Rain reports on a separate 15-second schedule, starting 8 seconds later.
    for elapsed in range(8, duration + 1, 15):
        total_tips = sum(tip <= elapsed for tip in tip_seconds)
        recent_tips = sum(elapsed - 60 < tip <= elapsed for tip in tip_seconds)
        db.add(
            RainReading(
                device_id=station.device_id,
                rain_mm=round(total_tips * RAIN_MM_PER_TIP, 2),
                rain_rate=round(recent_tips * RAIN_MM_PER_TIP * 60, 2),
                rssi=station.rssi,
                uptime_ms=station.uptime_ms - (duration - elapsed) * 1000,
                timestamp=started_at + timedelta(seconds=elapsed),
            )
        )
    return True


def main() -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    offline_last_heartbeat = now - timedelta(minutes=5)
    try:
        with Session(get_engine()) as db, db.begin():
            online_added = seed_station(
                db,
                Station(
                    device_id="demo-esp32-01",
                    mqtt_online=True,
                    last_heartbeat_at=now,
                    status_at=now,
                    fw="0.1.0",
                    uptime_ms=400_000,
                    rssi=-55,
                    water_sensor_status=WaterSensorHealth.HEALTHY,
                    rain_sensor_status=RainSensorHealth.HEALTHY,
                ),
                last_reading_at=now,
                water_levels=[25, 30, 38, 50, 65, 80, 84],
                tip_seconds=(12, 40, 55, 68, 90, 105, 119, 142, 158, 177),
                alert_samples={30: AlertLevel.WATCH, 90: AlertLevel.WARNING, 150: AlertLevel.DANGER},
            )
            offline_added = seed_station(
                db,
                Station(
                    device_id="demo-esp32-02",
                    mqtt_online=False,
                    last_heartbeat_at=offline_last_heartbeat,
                    status_at=offline_last_heartbeat + timedelta(seconds=10),
                    fw="0.1.0",
                    uptime_ms=650_000,
                    rssi=-72,
                    water_sensor_status=WaterSensorHealth.DEGRADED,
                    rain_sensor_status=RainSensorHealth.ERROR,
                ),
                last_reading_at=offline_last_heartbeat - timedelta(seconds=5),
                water_levels=[21, 26, 31, 30, 27],
                tip_seconds=(-190,),
                alert_samples={60: AlertLevel.WATCH},
            )
    except (RuntimeError, SQLAlchemyError):
        raise SystemExit("Could not seed demo data. Check DATABASE_URL and run database initialization first.") from None
    print(f"Demo stations inserted: {online_added + offline_added}. Existing stations were preserved.")


if __name__ == "__main__":
    main()
