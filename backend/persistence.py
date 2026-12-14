"""Neon Postgres checkpointer and Store lifecycle with in-memory fallback for local tests."""

from collections.abc import Iterator
from contextlib import contextmanager
import logging
from os import getenv

import psycopg
from dotenv import load_dotenv
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.postgres import PostgresStore
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

load_dotenv()
logger = logging.getLogger(__name__)

POOL_CONNECTION_KWARGS = {
    "autocommit": True,
    "connect_timeout": 15,
    "prepare_threshold": 0,
    "row_factory": dict_row,
}


def _open_pool(url: str) -> ConnectionPool:
    return ConnectionPool(
        conninfo=url,
        min_size=0,
        max_size=10,
        max_idle=120.0,
        max_lifetime=1800.0,
        timeout=15.0,
        open=False,
        kwargs=POOL_CONNECTION_KWARGS,
        check=ConnectionPool.check_connection,
    )


@contextmanager
def open_persistence(
    database_url: str | None = None,
    unpooled_url: str | None = None,
) -> Iterator[tuple[BaseCheckpointSaver, BaseStore]]:
    """Yield (PostgresSaver, PostgresStore) backed by Neon when DATABASE_URL is set, else in-memory."""
    url = (getenv("DATABASE_URL", "") if database_url is None else database_url).strip()
    if not url:
        yield InMemorySaver(), InMemoryStore()
        return

    direct_url = (
        getenv("DATABASE_URL_UNPOOLED", "") if unpooled_url is None else unpooled_url
    ).strip() or url

    try:
        with psycopg.connect(direct_url, **POOL_CONNECTION_KWARGS) as setup_conn:
            PostgresSaver(setup_conn).setup()
            PostgresStore(setup_conn).setup()
    except psycopg.OperationalError as exc:
        logger.warning("Neon Postgres unreachable at startup (%s); using in-memory persistence.", exc)
        yield InMemorySaver(), InMemoryStore()
        return

    with _open_pool(url) as pool:
        yield PostgresSaver(pool), PostgresStore(pool)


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

    with _open_pool(url) as pool:
        yield PostgresSaver(pool)
