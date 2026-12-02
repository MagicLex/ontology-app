# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Pull schema entities out of a catalog's frames.

The frames are those the source connectors returned, which the golden
fixture's recording of pagila and chinook gives back
(``dev_tools/fixtures/recorded_catalog.py``).
"""

from __future__ import annotations

from typing import Any, Protocol

import pandas as pd

from auto_ontology.catalog.normalize import normalize_columns, normalize_tables


class CatalogFrames(Protocol):
    """A database's catalog as frames: its tables, columns, views, primary
    keys and foreign keys, each a fresh frame per call."""

    database_name: str

    def get_tables(self) -> pd.DataFrame: ...

    def get_columns(self) -> pd.DataFrame: ...

    def get_views(self) -> pd.DataFrame: ...

    def get_pks(self) -> pd.DataFrame: ...

    def get_fks(self) -> pd.DataFrame: ...


class IncompleteCatalogExtractionError(RuntimeError):
    """Raised when listed relations do not have a complete column inventory."""


def _relation_keys(frame: "pd.DataFrame | None") -> set[tuple[str, str]]:
    if frame is None or frame.empty:
        return set()
    keys: set[tuple[str, str]] = set()
    for _, row in frame.iterrows():
        raw_schema = row.get("table_schema")
        raw_table = row.get("table_name")
        schema = "" if pd.isna(raw_schema) else str(raw_schema)
        table = "" if pd.isna(raw_table) else str(raw_table)
        if table:
            keys.add((schema, table))
    return keys


def _validate_relation_column_coverage(
    tables: "pd.DataFrame | None", columns: "pd.DataFrame | None"
) -> None:
    """Fail closed when the frames list relations they do not describe.

    A relation in ``get_tables()`` that ``get_columns()`` has no rows for is
    what a partial extraction looks like, and it is indistinguishable from a
    complete one: the catalog lands, and every query against the table fails.
    This turns a silently incomplete catalog into a loud failure before
    anything is written.
    """
    listed = _relation_keys(tables)
    if not listed:
        return
    described = _relation_keys(columns)
    missing = sorted(listed - described)
    if not missing:
        return
    preview = ", ".join(
        f"{schema + '.' if schema else ''}{table}" for schema, table in missing[:10]
    )
    suffix = "" if len(missing) <= 10 else f" (+{len(missing) - 10} more)"
    raise IncompleteCatalogExtractionError(
        f"Catalog extraction listed {len(listed)} relation(s), but "
        f"{len(missing)} had no described columns: {preview}{suffix}"
    )


def create_dataframe(
    catalog: CatalogFrames,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """The raw ``(tables, columns, views, pks, fks)`` frames of *catalog*,
    checked for column coverage."""
    tables = catalog.get_tables()
    columns = catalog.get_columns()
    views = catalog.get_views()
    pks = catalog.get_pks()
    fks = catalog.get_fks()
    _validate_relation_column_coverage(tables, columns)
    return tables, columns, views, pks, fks


def data_for_populate_tabular(catalog: CatalogFrames) -> dict[str, Any]:
    """Build the ``data`` dict ``populate_tabular_data()`` expects."""
    tables, columns, views, pks, fks = create_dataframe(catalog)
    tables = normalize_tables(tables)
    columns = normalize_columns(columns)
    data = {
        "database_name": catalog.database_name,
        "tables": tables,
        "columns": columns,
        "views": views,
        "pks": pks,
        "fks": fks,
    }
    return data


def extract_tabular_db_data(catalog: CatalogFrames | None = None) -> dict[str, Any]:
    """Step 1: pull schema entities from *catalog* into a data dict.

    Returns a data dict with keys ``database_name``, ``tables``, ``columns``,
    ``views``, ``pks`` and ``fks``, or ``{}`` when *catalog* is ``None``.
    """
    if catalog is None:
        return {}
    return data_for_populate_tabular(catalog)
