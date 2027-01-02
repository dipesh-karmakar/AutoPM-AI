"""Application-lifetime LangGraph checkpointer shared by graph invocations."""

from contextlib import contextmanager
from threading import RLock
from typing import Iterator

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph, StateGraph
from sqlalchemy.engine import make_url

_lock = RLock()
_checkpointer: BaseCheckpointSaver | None = None


def configure_checkpointer(checkpointer: BaseCheckpointSaver | None) -> None:
    global _checkpointer
    with _lock:
        _checkpointer = checkpointer


def current_checkpointer() -> BaseCheckpointSaver | None:
    with _lock:
        return _checkpointer


def compile_graph(builder: StateGraph) -> CompiledStateGraph:
    return builder.compile(checkpointer=current_checkpointer())


@contextmanager
def checkpointer_lifespan(database_url: str) -> Iterator[BaseCheckpointSaver]:
    """Use PostgreSQL checkpoints in Compose and an in-memory saver for SQLite.

    The checkpointer owns its own psycopg pool, separate from SQLAlchemy's
    request pool. Its setup step creates or upgrades LangGraph's checkpoint
    tables on application startup.
    """
    url = make_url(database_url)
    if not url.drivername.startswith("postgresql"):
        yield InMemorySaver()
        return

    from langgraph.checkpoint.postgres import PostgresSaver

    postgres_url = url.set(drivername="postgresql").render_as_string(hide_password=False)
    with PostgresSaver.from_conn_string(postgres_url) as checkpointer:
        checkpointer.setup()
        yield checkpointer
