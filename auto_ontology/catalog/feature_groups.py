# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The catalog from feature groups (plans D33 and D38).

``Database`` is the feature store, ``Schema`` one source of ``ontology.yaml``
(a data source's mounted tables, or the feature groups picked by name),
``Table`` a feature group and ``Column`` a feature. :func:`frames` fills the
frames :func:`~auto_ontology.catalog.write.populate_tabular_data` takes:
tables of type ``external``, ``cached`` or ``stream`` with the feature group's
name, version, id and feature store; features with name, type, description
and the column Trino addresses; primary keys; and the declared foreign keys
the sources stage read. There are no views and no query history.

A schema is the unit of reconciliation: :func:`ingest_schema` writes one
schema and deletes inside it only, and only from a listing that succeeded;
:func:`remove_unselected` removes the schemas of the sources ``ontology.yaml``
no longer names. A feature group's or feature's description replaces the
graph's unless a person certified the graph's, or the graph's is one
compile generated or a document gave and Hopsworks still holds a text the
app wrote there itself, which compile replaces next.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence

import pandas as pd

from auto_ontology.catalog.normalize import normalize_columns, normalize_tables
from auto_ontology.catalog.store.db import remove_schema
from auto_ontology.catalog.store.schemas import (
    replace_descriptions,
    schema_sources,
    set_schema_source,
)
from auto_ontology.catalog.write import populate_tabular_data
from auto_ontology.hopsworks.feature_groups import FeatureGroupInfo
from auto_ontology.hopsworks.sources_stage import ForeignKey, SourceOutcome
from auto_ontology.store import graph_schema, provenance
from auto_ontology.store.provenance import Source

logger = logging.getLogger(__name__)


def frames(
    schema: str, groups: Sequence[FeatureGroupInfo], foreign_keys: Iterable[ForeignKey]
) -> dict[str, pd.DataFrame]:
    """The writer's frames of one schema's feature groups."""
    tables = pd.DataFrame(
        [
            {
                "table_schema": schema,
                "table_name": group.name,
                "table_type": group.kind,
                "created": None,
                "description": group.description,
                "feature_group": group.name,
                "feature_group_version": group.version,
                "feature_group_id": group.id,
                "feature_store": group.feature_store,
            }
            for group in groups
        ]
    )
    columns = pd.DataFrame(
        [
            {
                "table_schema": schema,
                "table_name": group.name,
                "column_name": feature.name,
                "ordinal_position": position,
                "data_type": feature.type,
                "is_nullable": None,
                "description": feature.description,
                "source_column": feature.column,
            }
            for group in groups
            for position, feature in enumerate(group.features, start=1)
        ]
    )
    pks = pd.DataFrame(
        [
            {
                "table_schema": schema,
                "table_name": group.name,
                "column_name": name,
                "ordinal_position": position,
            }
            for group in groups
            for position, name in enumerate(group.primary_key, start=1)
        ],
        columns=["table_schema", "table_name", "column_name", "ordinal_position"],
    )
    fks = pd.DataFrame(
        [
            {
                "table_schema": schema,
                "table_name": key.table,
                "column_name": column,
                "referenced_schema": schema,
                "referenced_table": key.referenced_table,
                "referenced_column": referenced,
            }
            for key in foreign_keys
            for column, referenced in zip(
                key.columns, key.referenced_columns, strict=True
            )
        ],
        columns=[
            "table_schema",
            "table_name",
            "column_name",
            "referenced_schema",
            "referenced_table",
            "referenced_column",
        ],
    )
    return {"tables": tables, "columns": columns, "pks": pks, "fks": fks}


def ingest_schema(
    database_name: str, outcome: SourceOutcome
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Write ``outcome``'s schema under ``database_name`` and return what
    landed, with the ids of its tables and columns.

    The other schemas, their keys and their descriptions are not touched. A
    schema whose source now selects no feature group is emptied.
    """
    if not outcome.groups:
        _remove(database_name, outcome.schema, "it selects no feature group")
        return pd.DataFrame(), pd.DataFrame()
    data = frames(outcome.schema, outcome.groups, outcome.foreign_keys)
    data["tables"] = normalize_tables(data["tables"])
    data["columns"] = normalize_columns(data["columns"])
    data["database_name"] = database_name
    with provenance.source(Source.FEATURE_GROUP, outcome.schema):
        written = populate_tabular_data(data, num_workers=4, whole_database=False)
        schema = written[outcome.schema.lower()]
        stored = next(
            row
            for row in schema_sources(database_name)
            if row["name"] == outcome.schema
        )
        if stored["source"] != outcome.record:
            set_schema_source(stored["id"], outcome.record)
        _replace_descriptions(schema.tables_df, schema.columns_df, outcome.groups)
    return schema.tables_df, schema.columns_df


def _replace_descriptions(
    tables: pd.DataFrame, columns: pd.DataFrame, groups: Sequence[FeatureGroupInfo]
) -> None:
    """The feature groups' and features' descriptions over the graph's, but
    a certified one; a feature group without one leaves the graph's."""
    by_name = {group.name: group for group in groups}
    table_ids = dict(zip(tables["table_name"], tables["id"], strict=True))
    for name, group in by_name.items():
        with provenance.source(Source.FEATURE_GROUP, f"{group.name}:{group.version}"):
            replace_descriptions(
                graph_schema.TABLE, {table_ids[name]: group.description}
            )
            features = {feature.name: feature.description for feature in group.features}
            replace_descriptions(
                graph_schema.COLUMN,
                {
                    row["id"]: features.get(row["column_name"])
                    for row in columns.to_dict(orient="records")
                    if row["table_name"] == name
                },
            )


def remove_unselected(database_name: str, selected: Iterable[str]) -> list[str]:
    """Remove each schema of ``database_name`` that holds a source
    ``ontology.yaml`` no longer names; returns their names. A schema with no
    source record, which a source database filled, is left alone."""
    keep = set(selected)
    removed = []
    for row in schema_sources(database_name):
        if row["source"] is None or row["name"] in keep:
            continue
        _remove(database_name, row["name"], "ontology.yaml no longer names it")
        removed.append(row["name"])
    return removed


def _remove(database_name: str, schema: str, why: str) -> None:
    for row in schema_sources(database_name):
        if row["name"] == schema:
            logger.info("Removing source %s from the catalog: %s", schema, why)
            remove_schema(row["id"])
