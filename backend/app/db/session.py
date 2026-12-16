from collections.abc import Iterator
from functools import cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.core import config


@cache
def get_engine() -> Engine:
    if not config.DATABASE_URL:
        raise RuntimeError("Set DATABASE_URL in the root .env file.")
    return create_engine(config.DATABASE_URL)


def get_db() -> Iterator[Session]:
    with Session(get_engine()) as db:
        yield db


DbSession = Annotated[Session, Depends(get_db)]
