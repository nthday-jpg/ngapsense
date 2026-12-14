import logging
from contextlib import ExitStack, asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.api.auth import router as auth_router
from app.api.chatbot import router as chatbot_router
from app.api.stations import router as stations_router
from app.core.config import BrevoConfig, get_email_config, get_mqtt_config
from app.db.session import get_engine
from app.mqtt import MqttIngestion
from app.services.email_alerts import EmailAlerts

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = get_mqtt_config()
    email_config = get_email_config()
    # Construct clients at startup without waiting for PostgreSQL or the MQTT broker.
    engine = get_engine()
    with ExitStack() as cleanup:
        cleanup.callback(engine.dispose)
        on_water_alert = None
        if email_config is not None:
            worker = EmailAlerts(email_config, engine)
            worker.start()
            cleanup.callback(worker.stop)
            on_water_alert = worker.enqueue
            transport = "Brevo HTTPS" if isinstance(email_config, BrevoConfig) else "Gmail SMTP"
            logger.info("Email alerts enabled via %s", transport)
        else:
            logger.info("Email delivery is unconfigured; water alerts are stored in PostgreSQL")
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
    # Exception messages and tracebacks can include connection details or SQL parameters.
    logger.warning("Database error on %s %s (%s)", request.method, request.scope["route"].path, type(error).__name__)
    if isinstance(error, (OperationalError, PoolTimeoutError)):
        return JSONResponse(status_code=503, content={"detail": "Database unavailable"})
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
