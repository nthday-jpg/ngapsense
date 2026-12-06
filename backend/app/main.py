import logging
from contextlib import asynccontextmanager
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, DisconnectionError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from app.api.stations import router as stations_router
from app.db.session import get_db, get_engine
from app.services.stations import StationDataNotFound

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Validate configuration at startup, without requiring PostgreSQL to be online.
    engine = get_engine()
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(title="NgậpSense", lifespan=lifespan)
app.include_router(stations_router)


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
    route = request.scope["route"].path
    sqlstate = None
    unavailable = isinstance(error, (PoolTimeoutError, DisconnectionError))
    if isinstance(error, DBAPIError):
        sqlstate = error.orig.sqlstate if isinstance(error.orig, psycopg.Error) else None
        unavailable = error.connection_invalidated
        if sqlstate is not None:
            unavailable |= sqlstate.startswith("08") or sqlstate in {"53300", "57P01", "57P02", "57P03"}
        elif isinstance(error, OperationalError):
            # libpq may report connection setup failures (e.g. connection refused) without SQLSTATE.
            unavailable |= error.statement is None and isinstance(error.orig, psycopg.OperationalError)

    # Exception messages and tracebacks can include connection details or SQL parameters.
    logger.log(
        logging.WARNING if unavailable else logging.ERROR,
        "Database error on %s %s (%s, SQLSTATE %s)",
        request.method, route, type(error).__name__, sqlstate or "-",
    )
    if unavailable:
        content = {"database": "unavailable"} if route == "/health/db" else {"detail": "Database unavailable"}
        return JSONResponse(status_code=503, content=content)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.exception_handler(StationDataNotFound)
async def station_data_not_found(_request: Request, error: StationDataNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(error)})


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get(
    "/health/db",
    responses={500: {"description": "Internal server error"}, 503: {"description": "Database unavailable"}},
)
def database_health(db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    db.execute(text("SELECT 1")).scalar_one()
    return {"database": "connected"}
