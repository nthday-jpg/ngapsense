import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.api.auth import router as auth_router
from app.api.chatbot import router as chatbot_router
from app.api.stations import router as stations_router
from app.core import config
from app.db.session import get_engine
from app.mqtt import MqttIngestion

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine = get_engine()
    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            email_worker = worker if config.BREVO_API_KEY and config.BREVO_SENDER_EMAIL else None
            mqtt = MqttIngestion(engine, email_worker)
            app.state.mqtt_ingestion = mqtt
            try:
                mqtt.start()
                yield
            finally:
                mqtt.stop()
    finally:
        engine.dispose()


app = FastAPI(title="NgậpSense", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(stations_router)
app.include_router(chatbot_router)


@app.exception_handler(SQLAlchemyError)
async def database_error(_request: Request, error: SQLAlchemyError) -> JSONResponse:
    logger.warning("Database request failed (%s)", type(error).__name__)
    if isinstance(error, OperationalError):
        return JSONResponse(status_code=503, content={"detail": "Database unavailable"})
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
