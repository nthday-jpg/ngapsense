from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    Enum,
    ForeignKey,
    Index,
    Integer,
    false,
)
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


def _measurement_check(column: str, name: str, *, nullable: bool = False) -> CheckConstraint:
    # Subtracting a finite number from itself yields zero. NaN and infinities
    # yield NaN in PostgreSQL and NULL in SQLite.
    valid = f"{column} >= 0 AND COALESCE({column} - {column}, -1) = 0"
    if nullable:
        valid = f"{column} IS NULL OR ({valid})"
    return CheckConstraint(valid, name=name)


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


class Telemetry(Base):
    __tablename__ = "telemetry"
    __table_args__ = (
        _measurement_check("water_level", "ck_telemetry_water_level", nullable=True),
        _measurement_check("rain_mm", "ck_telemetry_rain_mm", nullable=True),
        _measurement_check("rain_rate", "ck_telemetry_rain_rate", nullable=True),
        CheckConstraint("(rain_mm IS NULL) = (rain_rate IS NULL)", name="ck_telemetry_rain_pair"),
        CheckConstraint("water_level IS NOT NULL OR rain_mm IS NOT NULL", name="ck_telemetry_has_measurement"),
        CheckConstraint("uptime_ms >= 0", name="ck_telemetry_uptime_ms"),
        Index("ix_telemetry_device_timestamp", "device_id", "timestamp", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id"))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    water_level: Mapped[float | None] = mapped_column(Double)
    rain_mm: Mapped[float | None] = mapped_column(Double)
    rain_rate: Mapped[float | None] = mapped_column(Double)
    rssi: Mapped[int | None]
    uptime_ms: Mapped[int | None] = mapped_column(BigInteger)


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


class WaterAlertRule(Base):
    __tablename__ = "water_alert_rules"
    __table_args__ = (_measurement_check("threshold_cm", "ck_water_alert_rules_threshold"),)

    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id", ondelete="CASCADE"), primary_key=True)
    threshold_cm: Mapped[float] = mapped_column(Double)
    above_threshold: Mapped[bool] = mapped_column(Boolean, server_default=false())


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
