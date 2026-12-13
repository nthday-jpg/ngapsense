import logging
from contextlib import ExitStack, asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, DisconnectionError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.api.auth import router as auth_router
from app.api.chatbot import router as chatbot_router
from app.api.stations import router as stations_router
from app.core.config import get_mqtt_config, get_smtp_config
from app.db.session import get_engine
from app.mqtt import MqttIngestion
from app.services.email_alerts import EmailAlerts

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = get_mqtt_config()
    smtp_config = get_smtp_config()
    # Construct clients at startup without waiting for PostgreSQL or the MQTT broker.
    engine = get_engine()
    with ExitStack() as cleanup:
        cleanup.callback(engine.dispose)
        on_water_alert = None
        if smtp_config is not None:
            worker = EmailAlerts(smtp_config)
            worker.start()
            cleanup.callback(worker.stop)
            on_water_alert = worker.enqueue
        else:
            logger.info("SMTP is unconfigured; water alerts are stored in PostgreSQL")
        ingestion = MqttIngestion(config, engine, on_water_alert=on_water_alert)
        cleanup.callback(ingestion.stop)
        ingestion.start()
        app.state.mqtt_ingestion = ingestion
        yield


app = FastAPI(title="NgậpSense", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(stations_router)
app.include_router(chatbot_router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    route = request.scope.get("route")
    if route is not None and route.path.startswith("/auth/"):
        # The default validation response can echo raw credential inputs.
        return JSONResponse(status_code=422, content={"detail": "Invalid authentication request"})
    return await request_validation_exception_handler(request, error)


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
    route = request.scope["route"].path
    sqlstate = None
    unavailable = isinstance(error, (PoolTimeoutError, DisconnectionError))
    if isinstance(error, DBAPIError):
        sqlstate = error.orig.sqlstate if isinstance(error.orig, psycopg.Error) else None
        unavailable |= error.connection_invalidated
        if sqlstate:
            unavailable |= sqlstate.startswith("08") or sqlstate in {
                "53300", "55P03", "57014", "57P01", "57P02", "57P03",
            }
        elif isinstance(error, OperationalError) and error.statement is None:
            # libpq connection setup failures can lack a SQLSTATE.
            unavailable |= isinstance(error.orig, psycopg.OperationalError)

    # Exception messages and tracebacks can include connection details or SQL parameters.
    logger.log(
        logging.WARNING if unavailable else logging.ERROR,
        "Database error on %s %s (%s, SQLSTATE %s)",
        request.method, route, type(error).__name__, sqlstate or "-",
    )
    if unavailable:
        return JSONResponse(status_code=503, content={"detail": "Database unavailable"})
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
