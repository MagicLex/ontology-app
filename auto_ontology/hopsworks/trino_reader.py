# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The jobs' reads of rows, through Trino as the member who runs them (plan D37).

:class:`TrinoReader` has the three members the profiling, key probe, join check
and entity resolution code took from a connector: ``execute(sql) -> DataFrame``,
``qualify(schema, table)`` and ``dialect``. ``qualify`` answers the table's
:meth:`~auto_ontology.hopsworks.bindings.Binding.select`, so a statement built
on it reads named columns under their feature names and never a source column
by its own name. Every statement has a row limit, enforced by the reader, and
a time limit, Trino's ``query_max_execution_time`` of the reader's
connection; a statement that Trino cancels, as a restart does, is run once
more.

A job builds one reader per catalog database from the feature groups the
graph records for it (:func:`reader_for`).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from typing import Any

import pandas as pd

from auto_ontology.hopsworks.bindings import DIALECT, Binding

logger = logging.getLogger(__name__)

#: Rows one statement may return. The statements carry their own ``LIMIT``;
#: this stops one that does not.
ROW_LIMIT = 100_000
#: Seconds one statement may run.
TIME_LIMIT_SECONDS = 300

#: Trino errors of a statement cancelled by something other than itself.
_CANCELLED = frozenset(
    {
        "ABANDONED_QUERY",
        "ADMINISTRATIVELY_KILLED",
        "NO_NODES_AVAILABLE",
        "PAGE_TRANSPORT_TIMEOUT",
        "REMOTE_TASK_ERROR",
        "SERVER_SHUTTING_DOWN",
        "USER_CANCELED",
    }
)


def cancelled(error: BaseException) -> bool:
    """Whether ``error`` is a statement cancelled under it or a lost connection."""
    if getattr(error, "error_name", None) in _CANCELLED:
        return True
    return type(error).__name__ in {"TrinoConnectionError", "ConnectionError"}


class TrinoReader:
    """Reads the bound feature groups of one catalog database through Trino.

    ``connect`` opens a DBAPI connection as the process's member; each thread
    gets its own. Thread-safe.
    """

    dialect = DIALECT
    supports_statement_timeout = False

    def __init__(
        self,
        database_name: str,
        bindings: Iterable[Binding],
        connect: Callable[[], Any],
        *,
        row_limit: int = ROW_LIMIT,
    ) -> None:
        self.database_name = database_name
        self._bindings = {
            (binding.schema.casefold(), binding.name.casefold()): binding
            for binding in bindings
        }
        self._connect = connect
        self._row_limit = row_limit
        self._local = threading.local()

    def binding(self, schema: str | None, table: str) -> Binding | None:
        """The binding of ``table``, of ``schema`` or, without one, of the
        only schema that has it."""
        if schema is not None:
            return self._bindings.get((schema.casefold(), table.casefold()))
        found = [
            b for (_, name), b in self._bindings.items() if name == table.casefold()
        ]
        return found[0] if len(found) == 1 else None

    def qualify(self, schema: str | None, table: str) -> str:
        """The table's features under their own names, as a subquery. Raises
        ``LookupError`` for a table with no binding."""
        binding = self.binding(schema, table)
        if binding is None:
            raise LookupError(f"no feature group is bound to {schema}.{table}")
        return binding.select()

    def execute(self, sql: str) -> pd.DataFrame:
        """The rows of ``sql``, at most the reader's row limit. Raises what
        Trino raises, after one more try when it cancelled the statement."""
        try:
            return self._run(sql)
        except Exception as err:
            if not cancelled(err):
                raise
            logger.warning("Trino cancelled a statement (%s); running it again", err)
            self._local.connection = None
            return self._run(sql)

    def _run(self, sql: str) -> pd.DataFrame:
        connection = getattr(self._local, "connection", None)
        if connection is None:
            connection = self._local.connection = self._connect()
        cursor = connection.cursor()
        try:
            cursor.execute(sql)
            rows = cursor.fetchmany(self._row_limit + 1)
            columns = [column[0] for column in cursor.description or ()]
            if len(rows) > self._row_limit:
                logger.warning(
                    "A statement returned more than %d rows; the rest were not read",
                    self._row_limit,
                )
                rows = rows[: self._row_limit]
                cancel = getattr(cursor, "cancel", None)
                if cancel is not None:
                    cancel()
        finally:
            close = getattr(cursor, "close", None)
            if close is not None:
                close()
        return pd.DataFrame([list(row) for row in rows], columns=columns)


def trino_connection(time_limit_seconds: int = TIME_LIMIT_SECONDS) -> Callable[[], Any]:
    """Opens a connection to Trino as the process's member, through the
    ``hopsworks`` client, with ``time_limit_seconds`` per statement."""

    def connect() -> Any:
        from auto_ontology.hopsworks.client import login

        return (
            login()
            .get_trino_api()
            .connect(
                source="auto-ontology",
                session_properties={
                    "query_max_execution_time": f"{time_limit_seconds}s"
                },
            )
        )

    return connect


_readers: dict[str, TrinoReader | None] = {}
_readers_lock = threading.Lock()


def reader_for(database_name: str) -> TrinoReader | None:
    """The process's reader of ``database_name``, the system's feature store,
    with a binding for each feature group the graph files under it; ``None``
    for another database. A feature group that cannot be bound is logged and
    left out, so its table is not read. Built on first use and kept: a job
    reads the selection it ingested."""
    key = database_name.casefold()
    with _readers_lock:
        if key not in _readers:
            _readers[key] = _build(database_name)
        return _readers[key]


def _build(database_name: str) -> TrinoReader | None:
    """``None`` also when Hopsworks cannot be read, which is logged: the
    stages then go on without reading rows, as without a reader."""
    from auto_ontology.catalog.store.schemas import feature_group_tables
    from auto_ontology.hopsworks.feature_groups import configured_feature_store

    try:
        store = configured_feature_store()
    except Exception:
        logger.exception("No Trino reader: the feature store cannot be read")
        return None
    if store.name.casefold() != database_name.casefold():
        return None
    return TrinoReader(
        database_name,
        bindings_of(store, feature_group_tables(database_name)),
        trino_connection(),
    )


def bindings_of(store: Any, tables: Iterable[dict[str, Any]]) -> list[Binding]:
    """The bindings of the graph's ``tables`` (``schema_name``,
    ``feature_group``, ``feature_group_version``), each read from ``store``;
    one that cannot be read or bound is logged and left out."""
    from auto_ontology.hopsworks.bindings import Unreadable, bind, catalog_of

    tables = list(tables)
    catalogs: dict[str, Any] = {}
    listed: list[dict[str, Any]] | None = None
    bindings: list[Binding] = []
    for table in tables:
        name, version = table["feature_group"], table["feature_group_version"]
        try:
            info = store.feature_group(name, int(version))
            if info is None:
                logger.warning("Feature group %s version %s is gone", name, version)
                continue
            if info.data_source and info.data_source not in catalogs:
                if listed is None:
                    listed = store.catalogs()
                catalogs[info.data_source] = catalog_of(
                    listed, info.data_source, store.id
                )
            known = [catalog for catalog in catalogs.values() if catalog is not None]
            bindings.append(bind(table["schema_name"], info, known))
        except Unreadable as reason:
            logger.warning("Trino cannot read %s: %s", name, reason)
        except Exception:
            logger.exception(
                "Could not read feature group %s version %s", name, version
            )
    return bindings
