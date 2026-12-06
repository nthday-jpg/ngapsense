from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.stations import router as stations_router
from app.db.session import get_db, get_engine, is_database_available
from app.services.stations import StationDataNotFound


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
async def database_error(_request: Request, _error: SQLAlchemyError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Database unavailable"})


@app.exception_handler(StationDataNotFound)
async def station_data_not_found(_request: Request, error: StationDataNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(error)})


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db")
def database_health(db: Annotated[Session, Depends(get_db)]) -> JSONResponse:
    if is_database_available(db):
        return JSONResponse(content={"database": "connected"})
    return JSONResponse(status_code=503, content={"database": "unavailable"})
