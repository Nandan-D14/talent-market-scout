"""Neon Postgres checkpointer lifecycle with in-memory fallback for local tests."""

from collections.abc import Iterator
from contextlib import contextmanager
from os import getenv

import psycopg
from dotenv import load_dotenv
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

load_dotenv()

POOL_CONNECTION_KWARGS = {
    "autocommit": True,
    "prepare_threshold": 0,
    "row_factory": dict_row,
}


@contextmanager
def open_checkpointer(
    database_url: str | None = None,
    unpooled_url: str | None = None,
) -> Iterator[BaseCheckpointSaver]:
    """Yield a PostgresSaver backed by Neon when DATABASE_URL is configured, else InMemorySaver."""
    url = (getenv("DATABASE_URL", "") if database_url is None else database_url).strip()
    if not url:
        yield InMemorySaver()
        return

    direct_url = (
        getenv("DATABASE_URL_UNPOOLED", "") if unpooled_url is None else unpooled_url
    ).strip() or url

    with psycopg.connect(direct_url, **POOL_CONNECTION_KWARGS) as setup_conn:
        PostgresSaver(setup_conn).setup()

    with ConnectionPool(
        conninfo=url,
        min_size=0,
        max_size=4,
        max_idle=300.0,
        open=False,
        kwargs=POOL_CONNECTION_KWARGS,
        check=ConnectionPool.check_connection,
    ) as pool:
        yield PostgresSaver(pool)
