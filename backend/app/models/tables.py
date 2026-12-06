from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Enum, ForeignKey, Index, false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.enums import AlertLevel, RainSensorHealth, WaterSensorHealth


def _text_enum(enum: type[StrEnum], constraint_name: str) -> Enum:
    return Enum(
        enum,
        values_callable=lambda members: [member.value for member in members],
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        length=None,
        name=constraint_name,
    )


def _measurement_check(column: str, name: str) -> CheckConstraint:
    # Subtracting a finite number from itself yields zero. NaN and infinities
    # yield NaN in PostgreSQL and NULL in SQLite.
    return CheckConstraint(f"{column} >= 0 AND COALESCE({column} - {column}, -1) = 0", name=name)


class Base(DeclarativeBase):
    pass


class Station(Base):
    __tablename__ = "stations"
    __table_args__ = (CheckConstraint("uptime_ms >= 0", name="ck_stations_uptime_ms"),)

    device_id: Mapped[str] = mapped_column(primary_key=True)
    # Live online status sets this flag, and offline status clears it. Online replays only update metadata.
    mqtt_online: Mapped[bool] = mapped_column(Boolean, server_default=false())
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fw: Mapped[str | None]
    uptime_ms: Mapped[int | None] = mapped_column(BigInteger)
    rssi: Mapped[int | None]
    water_sensor_status: Mapped[WaterSensorHealth | None] = mapped_column(
        _text_enum(WaterSensorHealth, "ck_stations_water_sensor")
    )
    rain_sensor_status: Mapped[RainSensorHealth | None] = mapped_column(
        _text_enum(RainSensorHealth, "ck_stations_rain_sensor")
    )


class WaterLevelReading(Base):
    __tablename__ = "water_level_readings"
    __table_args__ = (
        _measurement_check("water_level", "ck_water_level_readings_water_level"),
        CheckConstraint("uptime_ms >= 0", name="ck_water_level_readings_uptime_ms"),
        Index("ix_water_level_readings_device_timestamp", "device_id", "timestamp", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id"))
    water_level: Mapped[float]
    rssi: Mapped[int | None]
    uptime_ms: Mapped[int | None] = mapped_column(BigInteger)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RainReading(Base):
    __tablename__ = "rain_readings"
    __table_args__ = (
        _measurement_check("rain_mm", "ck_rain_readings_rain_mm"),
        _measurement_check("rain_rate", "ck_rain_readings_rain_rate"),
        CheckConstraint("uptime_ms >= 0", name="ck_rain_readings_uptime_ms"),
        Index("ix_rain_readings_device_timestamp", "device_id", "timestamp", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id"))
    rain_mm: Mapped[float]
    rain_rate: Mapped[float]
    rssi: Mapped[int | None]
    uptime_ms: Mapped[int | None] = mapped_column(BigInteger)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        _measurement_check("water_level", "ck_alerts_water_level"),
        Index("ix_alerts_device_timestamp", "device_id", "timestamp", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id"))
    level: Mapped[AlertLevel] = mapped_column(_text_enum(AlertLevel, "ck_alerts_level"))
    water_level: Mapped[float]
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
