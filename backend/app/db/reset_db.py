"""Preview or clear NgapSense monitoring data while preserving user accounts."""

import argparse

from sqlalchemy import Connection, func, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.db.live_demo import DEMO_LOCK
from app.db.session import get_engine
from app.models.tables import Alert, Station, Telemetry, WaterAlertRule

RESET_TABLES = {Alert.__tablename__, Station.__tablename__, Telemetry.__tablename__, WaterAlertRule.__tablename__}


def reset_database(connection: Connection, *, confirm: bool) -> bool:
    database, schema = connection.execute(select(func.current_database(), func.current_schema())).one()
    if schema is None:
        raise RuntimeError("No default PostgreSQL schema is available for the configured role.")
    url = connection.engine.url
    print(f"Target: {url.host}:{url.port or 5432} / {database}.{schema}", flush=True)

    tables = sorted(RESET_TABLES.intersection(inspect(connection).get_table_names(schema=schema)))
    if not tables:
        print("No NgapSense monitoring tables found in the target schema.")
        return False

    # Qualify each application table so a search-path fallback cannot change the target.
    quote = connection.dialect.identifier_preparer.quote_identifier
    qualified = [f"{quote(schema)}.{quote(name)}" for name in tables]
    print("A confirmed reset clears monitoring data and preserves user accounts.")
    if not confirm:
        for name, target in zip(tables, qualified, strict=True):
            count = connection.scalar(text(f"SELECT count(*) FROM {target}"))
            print(f"{name}: {count} rows")
        print("Preview only. Add --confirm to delete these rows and restart the table ID sequences.")
        return False

    if not connection.scalar(select(func.pg_try_advisory_xact_lock(DEMO_LOCK))):
        raise RuntimeError("Stop the live demo before clearing its database.")

    print(f"Clearing NgapSense tables: {', '.join(tables)}", flush=True)
    targets = ", ".join(f"ONLY {name}" for name in qualified)
    connection.execute(text(f"TRUNCATE TABLE {targets} RESTART IDENTITY RESTRICT"))
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm", action="store_true", help="Permanently delete monitoring data and keep user accounts.")
    args = parser.parse_args()

    try:
        engine = get_engine()
        try:
            with engine.begin() as connection:
                if not args.confirm:
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                deleted = reset_database(connection, confirm=args.confirm)
        finally:
            engine.dispose()
    except SQLAlchemyError:
        raise SystemExit("Could not reset the database. Check access, active writers and external foreign keys.") from None
    except RuntimeError as error:
        raise SystemExit(str(error)) from None

    if deleted:
        print("NgapSense monitoring data cleared. User accounts are preserved.")


if __name__ == "__main__":
    main()
