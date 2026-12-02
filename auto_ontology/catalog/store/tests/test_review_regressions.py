# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Regressions for defects found in review of the Postgres migration.

Each of these was silent: nothing raised, nothing failed, and the wrong value
was a plausible one. They are pinned here because the code paths that produce
them are not otherwise exercised end to end.
"""

from __future__ import annotations

import uuid

import pytest

from auto_ontology.catalog.store import registry
from auto_ontology.catalog.store.rows import upsert_row
from auto_ontology.catalog.store.schemas import get_schema_tables
from auto_ontology.dal.datasources import fetch_columns_for_table
from auto_ontology.dal.tests.builders import Ontology


@pytest.fixture
def db_name(ontology: Ontology) -> str:
    """A database name of this test's."""
    return f"rg-{uuid.uuid4().hex[:8]}"


def test_a_conflicting_upsert_does_not_rewrite_the_primary_key(db_name) -> None:
    """The conflict's update set must never contain ``id``.

    It did. Two ingests racing on the same natural key re-keyed the existing
    row to the loser's UUID, so every id the winner was holding — already
    written into child rows and returned to callers — pointed at nothing.

    The loser is a Table matched on a fresh id the store has never seen, so
    ``resolve_id`` misses and the write goes to the insert, where it collides
    with the winner's ``(schema_id, name)``.
    """
    db = upsert_row("Database", {"name": db_name}, {"name": db_name})
    schema = upsert_row("Schema", {"name": "s"}, {"name": "s"}, parent_id=db)
    winner = upsert_row(
        "Table", {"name": "orders"}, {"name": "orders"}, parent_id=schema
    )
    loser_id = str(uuid.uuid4())

    returned = upsert_row(
        "Table",
        {"id": loser_id},
        {"id": loser_id, "name": "orders", "table_type": "base table"},
        parent_id=schema,
    )

    assert returned == winner
    assert list(get_schema_tables(db_name, "s")["id"]) == [winner]
    table = fetch_columns_for_table(winner)
    assert table is not None and table["table_type"] == "base table"


def test_upsert_row_never_offers_id_for_update() -> None:
    """Guards the rule itself, not just one entity's behaviour."""
    for label in ("Database", "Schema", "Table", "Column"):
        spec = registry.entity_spec(label)
        values = registry.projected(label, {"id": "x", "name": "n"})
        skip = (
            set(spec.natural_key)
            | {spec.parent_column if p == "parent" else p for p in spec.natural_key}
            | {"id"}
        )
        assert "id" not in {k for k in values if k not in skip}, label
