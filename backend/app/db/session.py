from collections.abc import Iterator
from functools import cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core import config


@cache
def get_engine() -> Engine:
    if not config.DATABASE_URL:
        raise RuntimeError("Set DATABASE_URL in the root .env file.")
    return create_engine(config.DATABASE_URL)


@cache
def get_chatbot_engine() -> Engine:
    url = make_url(config.CHATBOT_DATABASE_URL).set(drivername="postgresql+psycopg")
    return create_engine(url, connect_args={
        "connect_timeout": 3,
        "options": "-c statement_timeout=3000 -c timezone=UTC0 -c default_transaction_read_only=on",
    })


def get_db() -> Iterator[Session]:
    with Session(get_engine()) as db:
        yield db


DbSession = Annotated[Session, Depends(get_db)]
