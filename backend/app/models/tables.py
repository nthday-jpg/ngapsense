from datetime import datetime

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

from app.core.enums import AlertLevel

DEFAULT_WATCH_CM = 10.0
DEFAULT_WARNING_CM = 30.0
DEFAULT_DANGER_CM = 45.0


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

    device_id: Mapped[str] = mapped_column(primary_key=True)
    # Live online status sets this flag, and offline status clears it. Retained online replays do not set it.
    mqtt_online: Mapped[bool] = mapped_column(Boolean, server_default=false())
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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
    level: Mapped[AlertLevel] = mapped_column(Enum(
        AlertLevel, values_callable=lambda members: [member.value for member in members],
        native_enum=False, create_constraint=True, validate_strings=True, length=None, name="ck_alerts_level",
    ))
    water_level: Mapped[float]
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WaterAlertRule(Base):
    __tablename__ = "water_alert_rules"
    __table_args__ = (
        CheckConstraint(
            "0 < watch_cm AND watch_cm < warning_cm AND warning_cm < danger_cm "
            "AND COALESCE(danger_cm - danger_cm, -1) = 0",
            name="ck_water_alert_rules_thresholds",
        ),
        CheckConstraint("current_level BETWEEN 0 AND 3", name="ck_water_alert_rules_current_level"),
    )

    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id", ondelete="CASCADE"), primary_key=True)
    watch_cm: Mapped[float] = mapped_column(Double, server_default=str(DEFAULT_WATCH_CM))
    warning_cm: Mapped[float] = mapped_column(Double, server_default=str(DEFAULT_WARNING_CM))
    danger_cm: Mapped[float] = mapped_column(Double, server_default=str(DEFAULT_DANGER_CM))
    current_level: Mapped[int] = mapped_column(server_default="0")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    email: Mapped[str] = mapped_column(server_default="")
