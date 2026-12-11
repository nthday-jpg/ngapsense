"""Create missing application tables."""

from sqlalchemy.exc import SQLAlchemyError

from app.db.session import get_engine
from app.models.tables import Base

SCHEMA_INIT_COMMAND = "uv run --directory backend python -m app.db.init_db"


def main() -> None:
    try:
        engine = get_engine()
        try:
            Base.metadata.create_all(engine)
        finally:
            engine.dispose()
    except (RuntimeError, SQLAlchemyError):
        raise SystemExit("Could not initialize tables. Check DATABASE_URL and database availability.") from None
    print("NgapSense database tables are ready.")


if __name__ == "__main__":
    main()
