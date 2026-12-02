# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""A selected feature group as Trino names it (plan D37).

A binding holds a feature group's identity, its Trino relation and the column
Trino addresses for each feature. Trino reads a mounted table through the
catalog created from its data source, by the source's own column names; the
graph and the semantic layer address the feature. So every statement the jobs
run reads a binding's :meth:`Binding.select`, which names each column and
aliases it to its feature, and addresses features only above it.

The relation (``HWORKS-3744_rev6_hopsworks_inventory.md`` 7.2 and 9.3):
``"<catalog>"."<group or database>"."<table>"`` for a mounted table, where a
single-database connector takes the group only, and
``"<delta|hudi|iceberg|hive>"."<project>_featurestore"."<name>_<version>"`` for
a cached or stream feature group, the schema being its feature store's name.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from auto_ontology.hopsworks.feature_groups import EXTERNAL, FeatureGroupInfo
from auto_ontology.utils.sql_identifiers import qualified_name, quoted_identifier

DIALECT = "trino"

#: Trino connectors whose catalog is bound to one database, so that a table's
#: schema is its group (``SemanticBuildController.java:603-604``).
SINGLE_DATABASE_CONNECTORS = frozenset(
    {"postgresql", "sqlserver", "redshift", "snowflake", "bigquery", "iceberg"}
)

_FORMAT_CATALOGS = {"DELTA": "delta", "HUDI": "hudi", "ICEBERG": "iceberg"}


class Unreadable(LookupError):
    """Trino cannot name the feature group's data."""


@dataclass(frozen=True)
class Catalog:
    """A project catalog created from a data source."""

    name: str
    connector_type: str
    data_source: str
    #: The system created it, rather than finding it.
    created: bool = False
    #: Trino's reason, when it refused the catalog.
    failure: str | None = None


def catalog_of(
    catalogs: Iterable[Mapping[str, Any]], data_source: str, feature_store_id: int
) -> Catalog | None:
    """The project catalog created from ``data_source``, as the semantic layer
    picks it: not private, not failed or being removed."""
    for found in catalogs:
        if found.get("createdFromDataSource") != data_source:
            continue
        store = found.get("createdFromFeaturestoreId")
        if store is not None and int(store) != int(feature_store_id):
            continue
        if found.get("scope", "PROJECT") != "PROJECT":
            continue
        if found.get("operation") == "REMOVE":
            continue
        return Catalog(
            name=str(found["name"]),
            connector_type=str(found.get("connectorType") or ""),
            data_source=data_source,
            failure=(found.get("failureReason") or "no reason given")
            if found.get("status") == "FAILED"
            else None,
        )
    return None


def table_relation(catalog: Catalog, schema: str | None, table: str) -> str:
    """A source table as Trino names it through ``catalog``."""
    return qualified_name(catalog.name, schema, table, dialect=DIALECT)


def mounted_schema(catalog: Catalog, database: str | None, group: str | None) -> str:
    """The Trino schema of a mounted table. Raises :class:`Unreadable` when a
    single-database connector's table has no group."""
    if catalog.connector_type in SINGLE_DATABASE_CONNECTORS:
        if not group:
            raise Unreadable(
                f"a {catalog.connector_type} catalog needs the table's schema"
            )
        return group
    schema = group or database
    if not schema:
        raise Unreadable("the table names neither a schema nor a database")
    return schema


def relation(info: FeatureGroupInfo, catalogs: Sequence[Catalog]) -> str:
    """Where Trino reads ``info``. Raises :class:`Unreadable` when it cannot:
    a mount over a query or with no catalog of its data source."""
    if info.kind != EXTERNAL:
        catalog = _FORMAT_CATALOGS.get(
            str(info.time_travel_format or "").upper(), "hive"
        )
        return qualified_name(
            catalog,
            info.feature_store.lower(),
            f"{info.name}_{info.version}",
            dialect=DIALECT,
        )
    if info.query or not info.table:
        raise Unreadable(f"{info.name} reads a query, which Trino cannot name")
    catalog = next((c for c in catalogs if c.data_source == info.data_source), None)
    if catalog is None:
        raise Unreadable(f"no Trino catalog of data source {info.data_source}")
    return table_relation(
        catalog, mounted_schema(catalog, info.database, info.group), info.table
    )


@dataclass(frozen=True)
class Binding:
    """One selected feature group: what it is, where Trino reads it, and the
    column Trino addresses for each feature."""

    #: The catalog schema the system files it under.
    schema: str
    id: int
    name: str
    version: int
    feature_store: str
    relation: str
    #: Feature name to column, in the feature group's order.
    columns: Mapping[str, str]

    def select(self, features: Iterable[str] | None = None) -> str:
        """A subquery reading ``features`` (all by default) under their own
        names. Raises ``KeyError`` for a feature the group does not have."""
        names = list(self.columns) if features is None else list(features)
        listed = ", ".join(
            f"{quoted_identifier(self.columns[name], DIALECT)} AS "
            f"{quoted_identifier(name, DIALECT)}"
            for name in names
        )
        return f"(SELECT {listed} FROM {self.relation})"


def bind(schema: str, info: FeatureGroupInfo, catalogs: Sequence[Catalog]) -> Binding:
    """The binding of ``info``, filed under ``schema``. Raises
    :class:`Unreadable` as :func:`relation` does."""
    return Binding(
        schema=schema,
        id=info.id,
        name=info.name,
        version=info.version,
        feature_store=info.feature_store,
        relation=relation(info, catalogs),
        columns={feature.name: feature.column for feature in info.features},
    )
