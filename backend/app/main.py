import logging
from contextlib import asynccontextmanager
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, DisconnectionError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from app.api.stations import router as stations_router
from app.core.config import get_mqtt_config, get_smtp_config
from app.db.init_db import SCHEMA_INIT_COMMAND
from app.db.session import get_db, get_engine
from app.models.tables import Base
from app.mqtt import MqttIngestion
from app.services.email_alerts import EmailAlerts
from app.services.stations import StationDataNotFound

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = get_mqtt_config()
    smtp_config = get_smtp_config()
    # Construct clients at startup without waiting for PostgreSQL or the MQTT broker.
    engine = get_engine()
    ingestion = None
    email_alerts = None
    app.state.mqtt = None
    app.state.alert_email_configured = smtp_config is not None
    try:
        if smtp_config is not None:
            worker = EmailAlerts(smtp_config)
            worker.start()
            email_alerts = worker
        else:
            logger.info("SMTP is unconfigured; water alerts are stored in PostgreSQL")
        ingestion = MqttIngestion(config, engine, on_water_alert=email_alerts.enqueue if email_alerts else None)
        ingestion.start()
        app.state.mqtt = ingestion
        yield
    finally:
        try:
            if ingestion is not None:
                ingestion.stop()
        finally:
            app.state.mqtt = None
            try:
                if email_alerts is not None:
                    email_alerts.stop()
            finally:
                engine.dispose()


app = FastAPI(title="NgậpSense", lifespan=lifespan)
app.include_router(stations_router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    if getattr(request.scope.get("route"), "name", None) == "put_water_alert":
        # Don't echo the invalid input: it may contain a non-JSON float such as infinity.
        return JSONResponse(status_code=422, content={"detail": "Invalid water alert settings"})
    return await request_validation_exception_handler(request, error)


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
    route = request.scope["route"].path
    sqlstate = None
    unavailable = isinstance(error, (PoolTimeoutError, DisconnectionError))
    if isinstance(error, DBAPIError):
        sqlstate = error.orig.sqlstate if isinstance(error.orig, psycopg.Error) else None
        unavailable = error.connection_invalidated
        if sqlstate is not None:
            unavailable |= sqlstate.startswith("08") or sqlstate in {
                "53300", "55P03", "57014", "57P01", "57P02", "57P03",
            }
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


@app.get("/health/mqtt", responses={503: {"description": "MQTT broker disconnected"}})
async def mqtt_health(request: Request) -> JSONResponse:
    ingestion = request.app.state.mqtt
    connected = ingestion is not None and ingestion.connected
    return JSONResponse(
        status_code=200 if connected else 503,
        content={"connected": connected, "subscribed": connected and ingestion.subscribed},
    )


@app.get(
    "/health/db",
    responses={500: {"description": "Internal server error"}, 503: {"description": "Database unavailable or schema incomplete"}},
)
def database_health(db: Annotated[Session, Depends(get_db)]) -> JSONResponse:
    missing = db.execute(text("""
        SELECT required.name FROM unnest(CAST(:tables AS text[])) AS required(name)
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_class
            WHERE oid = pg_catalog.to_regclass(required.name) AND relkind IN ('r', 'p')
        )
        ORDER BY required.name
    """), {"tables": list(Base.metadata.tables)}).scalars().all()
    if missing:
        return JSONResponse(status_code=503, content={
            "database": "schema_incomplete",
            "missing_tables": missing,
            "detail": f"Run {SCHEMA_INIT_COMMAND}",
        })
    return JSONResponse({"database": "connected"})
