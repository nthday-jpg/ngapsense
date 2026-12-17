from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Double, ForeignKey, Index
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

DEFAULT_WATCH_CM = 10.0
DEFAULT_WARNING_CM = 30.0
DEFAULT_DANGER_CM = 45.0


class Base(DeclarativeBase):
    pass


class Station(Base):
    __tablename__ = "stations"

    device_id: Mapped[str] = mapped_column(primary_key=True)
    watch_cm: Mapped[float] = mapped_column(Double, server_default=str(DEFAULT_WATCH_CM))
    warning_cm: Mapped[float] = mapped_column(Double, server_default=str(DEFAULT_WARNING_CM))
    danger_cm: Mapped[float] = mapped_column(Double, server_default=str(DEFAULT_DANGER_CM))
    current_level: Mapped[int] = mapped_column(server_default="0")


class Telemetry(Base):
    __tablename__ = "telemetry"
    __table_args__ = (Index("ix_telemetry_device_timestamp", "device_id", "timestamp", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id"))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    water_level: Mapped[float | None] = mapped_column(Double)
    rain_mm: Mapped[float | None] = mapped_column(Double)
    rain_delta_mm: Mapped[float | None] = mapped_column(Double)
    rain_rate: Mapped[float | None] = mapped_column(Double)
    uptime_ms: Mapped[int | None] = mapped_column(BigInteger)


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (Index("ix_alerts_timestamp", "timestamp", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("stations.device_id"))
    level: Mapped[int]
    water_level: Mapped[float]
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    email: Mapped[str] = mapped_column(server_default="")
