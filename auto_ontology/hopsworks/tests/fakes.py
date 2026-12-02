# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Shared fakes of Hopsworks and Trino for the tests of the sources stage, the
feature group extraction, the bindings and the jobs that read through Trino.

None needs a cluster: :class:`FakeFeatureStore` stands for
:class:`~auto_ontology.hopsworks.feature_groups.HopsworksFeatureStore` (the
feature store, a data source's REST listing, the Trino catalog API and the
Platform Intelligence model), :class:`FakeTrino` for Trino answering the
statements the stage runs, :class:`SqliteTrino` for a
:class:`~auto_ontology.hopsworks.trino_reader.TrinoReader` over in-memory
SQLite, and :class:`FakeRecord` for ``system.yaml``.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

import pandas as pd

from auto_ontology.hopsworks.bindings import Binding
from auto_ontology.hopsworks.feature_groups import (
    CACHED,
    EXTERNAL,
    AppTables,
    CatalogRefused,
    Feature,
    FeatureGroupInfo,
    PlatformIntelligenceOff,
    TableListing,
)

PROJECT = "ontmount"
STORE = f"{PROJECT}_featurestore"
STORE_ID = 67


def cached_group(
    name: str,
    version: int = 1,
    columns: Iterable[tuple[str, str]] = (("id", "bigint"),),
    *,
    key: tuple[str, ...] = ("id",),
    description: str | None = None,
    group_id: int = 0,
    time_travel_format: str = "DELTA",
) -> FeatureGroupInfo:
    """A cached feature group of :data:`STORE`."""
    return FeatureGroupInfo(
        id=group_id or abs(hash((name, version))) % 100_000,
        name=name,
        version=version,
        feature_store=STORE,
        kind=CACHED,
        features=tuple(
            Feature(column, column_type, primary=column in key)
            for column, column_type in columns
        ),
        description=description,
        time_travel_format=time_travel_format,
    )


@dataclass
class FakeFeatureStore:
    """The feature store, its data sources and catalogs, in memory.

    ``data_sources`` maps a data source's name to its databases, each to its
    tables. ``connector_types`` is the Trino connector a catalog of each data
    source gets. ``refuse_catalogs`` answers a create as a Data scientist's
    would be; ``inferred`` answers the Platform Intelligence model by table
    column names, ``None`` meaning the model is off.
    """

    name: str = STORE
    id: int = STORE_ID
    project_name: str = PROJECT
    online_database: str = PROJECT
    groups: dict[tuple[str, int], FeatureGroupInfo] = field(default_factory=dict)
    #: What the apps' registry answers; ``None`` for a registry that fails.
    apps: AppTables | None = field(default_factory=lambda: AppTables(frozenset(), ()))
    data_sources: dict[str, dict[str, list[TableListing]]] = field(default_factory=dict)
    connector_types: dict[str, str] = field(default_factory=dict)
    catalog_list: list[dict[str, Any]] = field(default_factory=list)
    capability: dict[str, Any] = field(
        default_factory=lambda: {
            "dynamicCatalogs": True,
            "nextScheduledRestart": "2026-12-01T10:01:00Z",
        }
    )
    refuse_catalogs: bool = False
    inferred: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None
    keywords_of: dict[tuple[str, int], list[str]] = field(default_factory=dict)
    #: Every call that changes Hopsworks, in order.
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    inference_requests: list[list[dict[str, Any]]] = field(default_factory=list)
    refuse_descriptions: set[str] = field(default_factory=set)
    _next_id: int = 1000

    def add(self, info: FeatureGroupInfo) -> FeatureGroupInfo:
        self.groups[(info.name, info.version)] = info
        return info

    # feature groups

    def feature_group(self, name: str, version: int) -> FeatureGroupInfo | None:
        return self.groups.get((name, version))

    def feature_groups(self) -> list[FeatureGroupInfo]:
        return [replace(info, features=()) for info in self.groups.values()]

    def app_tables(self) -> AppTables:
        if self.apps is None:
            raise PermissionError("403: the job may not list the project's apps")
        return self.apps

    def mounts_of(self, data_source: str) -> list[FeatureGroupInfo]:
        return [
            replace(info, features=())
            for info in self.groups.values()
            if info.kind == EXTERNAL and info.data_source == data_source
        ]

    def taken(self) -> set[str]:
        return {name for name, _ in self.groups}

    def create_external(
        self,
        name: str,
        table: TableListing,
        data_source: str,
        features: list[Feature],
        description: str | None,
        event_time: str | None,
    ) -> FeatureGroupInfo:
        self._next_id += 1
        info = FeatureGroupInfo(
            id=self._next_id,
            name=name,
            version=1,
            feature_store=self.name,
            kind=EXTERNAL,
            features=tuple(features),
            description=description,
            event_time=event_time,
            data_source=data_source,
            database=table.database,
            group=table.group,
            table=table.table,
        )
        self.calls.append(("create_external", name, data_source, table.table))
        self.add(info)
        return replace(info, features=())

    def append_features(self, name: str, version: int, features: list[Feature]) -> None:
        self.calls.append(("append_features", name, [f.name for f in features]))
        info = self.groups[(name, version)]
        self.add(replace(info, features=(*info.features, *features)))

    def write_descriptions(
        self, name: str, version: int, description: str | None, features: dict[str, str]
    ) -> None:
        if name in self.refuse_descriptions:
            raise RuntimeError(
                f"{name} is missing a mandatory tag: metadata cannot be updated"
            )
        self.calls.append(("write_descriptions", name, description, dict(features)))
        info = self.groups[(name, version)]
        self.add(
            replace(
                info,
                description=description or info.description,
                features=tuple(
                    replace(f, description=features.get(f.name, f.description))
                    for f in info.features
                ),
            )
        )

    def keywords(self, name: str, version: int) -> list[str]:
        return list(self.keywords_of.get((name, version), []))

    def set_keywords(self, name: str, version: int, keywords: list[str]) -> None:
        self.calls.append(("set_keywords", name, list(keywords)))
        self.keywords_of[(name, version)] = list(keywords)

    # data sources

    def databases(self, data_source: str) -> list[str]:
        return list(self.data_sources[data_source])

    def tables(self, data_source: str, database: str) -> list[TableListing]:
        return list(self.data_sources[data_source].get(database, []))

    def infer_metadata(
        self, data_source: str, columns: list[dict[str, Any]]
    ) -> dict[str, Any]:
        self.inference_requests.append(columns)
        if self.inferred is None:
            raise PlatformIntelligenceOff("the LLM API key is not configured")
        return self.inferred(columns)

    # catalogs

    def catalogs(self) -> list[dict[str, Any]]:
        return list(self.catalog_list)

    def capabilities(self) -> dict[str, Any]:
        return dict(self.capability)

    def create_catalog(self, data_source: str) -> dict[str, Any]:
        if self.refuse_catalogs:
            raise CatalogRefused("403: may not create or change the project's catalogs")
        catalog = {
            "name": f"{self.project_name}__{data_source}",
            "connectorType": self.connector_types.get(data_source, "mysql"),
            "createdFromDataSource": data_source,
            "createdFromFeaturestoreId": self.id,
            "scope": "PROJECT",
            "status": "PENDING_SYNC",
        }
        self.calls.append(("create_catalog", data_source))
        self.catalog_list.append(catalog)
        return catalog


Answer = pd.DataFrame | BaseException | Callable[[str], pd.DataFrame]


@dataclass
class FakeTrino:
    """Trino answering statements by the first pattern that matches them.

    An answer is a frame, an exception to raise, or a callable of the
    statement. A statement no pattern matches raises ``AssertionError``.
    """

    answers: list[tuple[str, Answer]] = field(default_factory=list)
    executed: list[str] = field(default_factory=list)

    def on(self, pattern: str, answer: Answer) -> FakeTrino:
        self.answers.insert(0, (pattern, answer))
        return self

    def execute(self, sql: str) -> pd.DataFrame:
        self.executed.append(sql)
        for pattern, answer in self.answers:
            if re.search(pattern, sql, re.IGNORECASE | re.DOTALL):
                if isinstance(answer, BaseException):
                    raise answer
                if callable(answer):
                    return answer(sql)
                return answer
        raise AssertionError(f"no answer for {sql}")


def described(*columns: tuple[str, str] | tuple[str, str, str]) -> pd.DataFrame:
    """What Trino's ``DESCRIBE`` answers for ``(column, type[, comment])``."""
    return pd.DataFrame(
        [(c[0], c[1], "", c[2] if len(c) > 2 else "") for c in columns],
        columns=["Column", "Type", "Extra", "Comment"],
    )


def unique_probe(total: int, distinct: int, nulls: int = 0) -> pd.DataFrame:
    return pd.DataFrame(
        [(total, distinct, nulls)], columns=["total_rows", "distinct_rows", "null_rows"]
    )


def declared_keys(*rows: tuple[Any, ...]) -> pd.DataFrame:
    """The pass-through's answer: ``(schema, table, column, kind, position,
    referenced schema, referenced table, referenced column)`` rows."""
    return pd.DataFrame(
        list(rows),
        columns=[
            "table_schema",
            "table_name",
            "column_name",
            "key_kind",
            "key_position",
            "referenced_table_schema",
            "referenced_table_name",
            "referenced_column_name",
        ],
    )


@dataclass
class FakeRecord:
    """``system.yaml``'s ``sources`` block, in memory."""

    catalogs: dict[str, dict[str, Any]] = field(default_factory=dict)
    mounts: dict[tuple[str, int], dict[str, Any]] = field(default_factory=dict)

    def created_mounts(self) -> set[tuple[str, int]]:
        return {key for key, mount in self.mounts.items() if mount["created"]}

    def recorded_mounts(self) -> set[tuple[str, int]]:
        return set(self.mounts)

    def catalog(self, name: str, data_source: str, created: bool) -> None:
        stored = self.catalogs.get(name, {})
        self.catalogs[name] = {
            "data_source": data_source,
            "created": created or bool(stored.get("created")),
        }

    def mount(
        self,
        name: str,
        version: int,
        feature_group_id: int,
        data_source: str,
        table: str,
        created: bool,
    ) -> None:
        stored = self.mounts.get((name, version), {})
        self.mounts[(name, version)] = {
            "id": feature_group_id,
            "data_source": data_source,
            "table": table,
            "created": created or bool(stored.get("created")),
        }


class SqliteTrino:
    """A Trino reader over in-memory SQLite: the tables are created with the
    source's column names, and :meth:`qualify` answers the bindings' aliasing
    subquery, so a statement reads features as the real reader's do."""

    dialect = "trino"
    supports_statement_timeout = False

    def __init__(self, database_name: str, bindings: Iterable[Binding] = ()) -> None:
        self.database_name = database_name
        self.connection = sqlite3.connect(":memory:", check_same_thread=False)
        self.bindings = {(b.schema, b.name): b for b in bindings}
        self.executed: list[str] = []

    def load(self, binding: Binding, rows: list[tuple[Any, ...]]) -> SqliteTrino:
        """Create the table of ``binding`` under its relation's last part,
        with its source columns, holding ``rows``."""
        self.bindings[(binding.schema, binding.name)] = binding
        table = _sqlite_table(binding)
        columns = list(binding.columns.values())
        self.connection.execute(
            f'CREATE TABLE "{table}" ({", ".join(f"{chr(34)}{c}{chr(34)}" for c in columns)})'
        )
        self.connection.executemany(
            f'INSERT INTO "{table}" VALUES ({", ".join("?" for _ in columns)})', rows
        )
        return self

    def binding(self, schema: str | None, table: str) -> Binding | None:
        found = [
            b
            for (s, name), b in self.bindings.items()
            if name == table and (schema is None or s == schema)
        ]
        return found[0] if len(found) == 1 else None

    def qualify(self, schema: str | None, table: str) -> str:
        binding = self.binding(schema, table)
        if binding is None:
            raise LookupError(f"no feature group is bound to {schema}.{table}")
        return replace(binding, relation=f'"{_sqlite_table(binding)}"').select()

    def execute(self, sql: str) -> pd.DataFrame:
        self.executed.append(sql)
        cursor = self.connection.execute(sql)
        columns = [d[0] for d in cursor.description or ()]
        return pd.DataFrame(cursor.fetchall(), columns=columns)


def _sqlite_table(binding: Binding) -> str:
    return f"{binding.schema}__{binding.name}"
