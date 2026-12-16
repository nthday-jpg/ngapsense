"""Create missing application tables in the configured PostgreSQL database."""

from app.db.session import get_engine
from app.models.tables import Base


def main() -> None:
    Base.metadata.create_all(get_engine())
    print("NgapSense database tables are ready.")


if __name__ == "__main__":
    main()
