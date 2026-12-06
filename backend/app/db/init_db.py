"""Create missing application tables and import readings from an existing telemetry table."""

from sqlalchemy import Connection, MetaData, Table, inspect, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import get_engine
from app.models.tables import Base, RainReading, WaterLevelReading


def import_legacy_telemetry(connection: Connection) -> None:
    if not inspect(connection).has_table("telemetry"):
        return

    legacy = Table("telemetry", MetaData(), autoload_with=connection)
    for target, measurements in (
        (WaterLevelReading.__table__, ("water_level",)),
        (RainReading.__table__, ("rain_mm", "rain_rate")),
    ):
        fields = ("device_id", *measurements, "rssi", "uptime_ms", "timestamp")
        source = select(legacy.c.id, *(legacy.c[field] for field in fields)).order_by(legacy.c.id)
        statement = (
            insert(target)
            .from_select(("legacy_telemetry_id", *fields), source)
            .on_conflict_do_nothing(index_elements=[target.c.legacy_telemetry_id])
        )
        connection.execute(statement)


def main() -> None:
    try:
        with get_engine().begin() as connection:
            Base.metadata.create_all(connection)
            import_legacy_telemetry(connection)
    except (RuntimeError, SQLAlchemyError):
        raise SystemExit("Could not initialize tables. Check DATABASE_URL and database availability.") from None
    print("NgapSense database tables are ready.")


if __name__ == "__main__":
    main()
