from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Double, ForeignKey, Index, Integer
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

DEFAULT_WATCH_CM = 10.0
DEFAULT_WARNING_CM = 30.0
DEFAULT_DANGER_CM = 45.0


class Base(DeclarativeBase):
    pass


class Station(Base):
    __tablename__ = "stations"

    device_id: Mapped[str] = mapped_column(primary_key=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Telemetry(Base):
    __tablename__ = "telemetry"
    __table_args__ = (Index("ix_telemetry_device_timestamp", "device_id", "timestamp", "id"),)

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
        CheckConstraint("level IN ('watch', 'warning', 'danger')", name="ck_alerts_level"),
        Index("ix_alerts_device_timestamp", "device_id", "timestamp", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id"))
    level: Mapped[str]
    water_level: Mapped[float]
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WaterAlertRule(Base):
    __tablename__ = "water_alert_rules"
    __table_args__ = (
        CheckConstraint(
            "0 < watch_cm AND watch_cm < warning_cm AND warning_cm < danger_cm",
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
