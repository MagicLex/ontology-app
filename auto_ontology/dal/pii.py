# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Persistence for automatic PII classification: the ``PII`` tag on columns,
carried onto the attributes built from them and taken off again, and the
value profiles of tagged columns withheld.

The source of truth is the label on the column, whoever applied it. A
ColumnAttribute is built from a column by ``HAS_ATTRIBUTE``, takes part only
as a property of a Term (``PROPERTY_OF``), and is handled once: its
``pii_processed`` says so, and is cleared again when the column loses the tag.
"""

from __future__ import annotations

from typing import Any

from auto_ontology.dal.datasources import VALUE_PROFILE_COLUMNS
from auto_ontology.dal.tags import (
    PII_TAG_NAME,
    TARGET_COLUMN,
    TARGET_COLUMN_ATTRIBUTE,
    detach_tag,
    get_tag_by_name,
    insert_labels,
)
from auto_ontology.store import cypher
from auto_ontology.store.context import graph_transaction


def mark_columns_pii_processed(column_ids: list[str]) -> int:
    """Mark classified columns as processed and return how many were not
    already. Each batch of :data:`~auto_ontology.store.cypher.BATCH` ids is
    one statement."""
    rows = cypher.write_rows(
        "UNWIND $rows AS id\n"
        "MATCH (c:Column {id: id})\n"
        "WHERE NOT coalesce(c.pii_processed, false)\n"
        + cypher.changing("c", "SET c.pii_processed = true")
        + "\nRETURN count(c) AS marked",
        dict.fromkeys(column_ids),
    )
    return sum(int(row["marked"]) for row in rows)


def pii_tagged_column_ids(column_ids: list[str]) -> set[str]:
    """The subset of *column_ids* that carry the ``PII`` tag, however it got
    there. Empty when there is no ``PII`` tag."""
    ids = [column_id for column_id in dict.fromkeys(column_ids) if column_id]
    if not ids:
        return set()
    pii_tag = get_tag_by_name(PII_TAG_NAME)
    if pii_tag is None:
        return set()
    rows = cypher.read_rows(
        "UNWIND $rows AS id\n"
        "MATCH (c:Column {id: id})\n"
        "MATCH (c)-[:TAGGED]->(g:Tag)\n"
        "WHERE g.id = $tag_id\n"
        "RETURN c.id AS id",
        ids,
        tag_id=str(pii_tag["id"]),
    )
    return {str(row["id"]) for row in rows}


def _tagged_columns(column_ids: list[str] | None, tail: str) -> list[dict[str, Any]]:
    """The rows of *tail*, which goes on from a ``PII``-tagged column ``c``:
    every such column, or those among *column_ids*. Nothing when there is no
    ``PII`` tag or *column_ids* names no column."""
    pii_tag = get_tag_by_name(PII_TAG_NAME)
    if pii_tag is None:
        return []
    tag_id = str(pii_tag["id"])
    if column_ids is None:
        return cypher.read(
            f"MATCH (g:Tag {{id: $tag_id}})\nMATCH (c:Column)-[:TAGGED]->(g)\n{tail}",
            tag_id=tag_id,
        )
    ids = [column_id for column_id in dict.fromkeys(column_ids) if column_id]
    return cypher.read_rows(
        "UNWIND $rows AS id\n"
        "MATCH (c:Column {id: id})\n"
        "MATCH (c)-[:TAGGED]->(g:Tag)\n"
        f"WHERE g.id = $tag_id\n{tail}",
        ids,
        tag_id=tag_id,
    )


def clear_values_of_pii_columns(column_ids: list[str] | None = None) -> int:
    """Remove the value profile, every property in
    :data:`~auto_ontology.dal.datasources.VALUE_PROFILE_COLUMNS`, of the
    ``PII``-tagged columns that still hold one, or of those among
    *column_ids*. Returns how many were cleared; a second pass clears none.

    Each batch of :data:`~auto_ontology.store.cypher.BATCH` columns is one
    statement.
    """
    holding = " OR ".join(f"c.{name} IS NOT NULL" for name in VALUE_PROFILE_COLUMNS)
    ids = [
        row["id"]
        for row in _tagged_columns(
            column_ids, f"WITH c WHERE {holding}\nRETURN c.id AS id"
        )
    ]
    cleared = ", ".join(f"c.{name} = null" for name in VALUE_PROFILE_COLUMNS)
    cypher.write_rows(
        "UNWIND $rows AS id\n"
        "MATCH (c:Column {id: id})\n" + cypher.changing("c", f"SET {cleared}"),
        ids,
    )
    return len(ids)


def fetch_pii_column_ids(column_ids: list[str] | None = None) -> list[str]:
    """The ids of every ``PII``-tagged column, or of those among
    *column_ids*, in no order."""
    return [str(row["id"]) for row in _tagged_columns(column_ids, "RETURN c.id AS id")]


def fetch_attributes_of_pii_columns(
    column_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """``attribute_id``, ``table_id`` and ``database_name`` of every
    ColumnAttribute a ``PII``-tagged column has, whatever its profile holds:
    every tagged column, or those among *column_ids*. One row per column and
    attribute, in no order."""
    return [
        dict(row)
        for row in _tagged_columns(
            column_ids,
            "MATCH (c)-[:HAS_ATTRIBUTE]->(a:ColumnAttribute)\n"
            "MATCH (t:Table)-[:CONTAINS]->(c)\n"
            "MATCH (s:Schema)-[:CONTAINS]->(t)\n"
            "MATCH (d:Database)-[:CONTAINS]->(s)\n"
            "RETURN a.id AS attribute_id, t.id AS table_id, d.name AS database_name",
        )
    ]


#: The unprocessed attributes of a Term built from a column carrying
#: ``$tag_id``. ``HAS_ATTRIBUTE`` only: a ``SEMANTIC_FK`` says the column
#: references an attribute described elsewhere, which a PII key does not make
#: PII.
_CANDIDATES = (
    "MATCH (g:Tag {id: $tag_id})\n"
    "MATCH (c:Column)-[:TAGGED]->(g)\n"
    "MATCH (c)-[:HAS_ATTRIBUTE]->(a:ColumnAttribute)\n"
    "WHERE NOT coalesce(a.pii_processed, false)\n"
    "  AND EXISTS { (a)-[:PROPERTY_OF]->(:Term) }\n"
    "RETURN DISTINCT a.id AS id"
)


def tag_attributes_of_tagged_columns(tag_id: str) -> int:
    """Copy *tag_id* from tagged columns onto the column attributes built
    from them, and return how many were newly labelled.

    Each candidate (:data:`_CANDIDATES`) is labelled unless it already is, by
    nobody and no rule, and marked processed, so it is never a candidate
    again: a label a person takes off stays off. An attribute built from no
    tagged column stays unprocessed. Each batch of
    :data:`~auto_ontology.store.cypher.BATCH` candidates is one unit.
    """
    ids = [row["id"] for row in cypher.read(_CANDIDATES, tag_id=tag_id)]
    labelled = 0
    for batch in cypher.batches(ids):
        with graph_transaction():
            labelled += insert_labels(TARGET_COLUMN_ATTRIBUTE, [tag_id], batch)
            cypher.write_rows(
                "UNWIND $rows AS id\n"
                "MATCH (a:ColumnAttribute {id: id})\n"
                + cypher.changing("a", "SET a.pii_processed = true"),
                batch,
            )
    return labelled


def untag_attributes_of_column(column_id: str, tag_id: str) -> None:
    """Drop *tag_id* from the attributes of *column_id* after the column lost it.

    Call this after the column's own label is gone. Every ColumnAttribute the
    column has by ``HAS_ATTRIBUTE`` loses the label and its ``pii_processed``.
    One unit.
    """
    with graph_transaction():
        column_attr_ids = [
            row["id"]
            for row in cypher.read(
                "MATCH (c:Column {id: $column_id})\n"
                "MATCH (c)-[:HAS_ATTRIBUTE]->(a:ColumnAttribute)\n"
                "RETURN a.id AS id",
                column_id=column_id,
            )
        ]
        for attr_id in column_attr_ids:
            detach_tag(tag_id=tag_id, kind=TARGET_COLUMN_ATTRIBUTE, item_id=attr_id)
        cypher.write_rows(
            "UNWIND $rows AS id\n"
            "MATCH (a:ColumnAttribute {id: id})\n"
            + cypher.changing("a", "SET a.pii_processed = false"),
            column_attr_ids,
        )


def untag_attributes_of_columns_being_deleted(column_ids: list[str]) -> None:
    """Drop PII from attributes before *column_ids* leave the catalog.

    PII comes off the columns first. One unit. Nothing happens when there is
    no ``PII`` tag.
    """
    ids = list(dict.fromkeys(column_id for column_id in column_ids if column_id))
    if not ids:
        return
    pii_tag = get_tag_by_name(PII_TAG_NAME)
    if pii_tag is None:
        return
    pii_id = str(pii_tag["id"])
    with graph_transaction():
        for column_id in ids:
            detach_tag(tag_id=pii_id, kind=TARGET_COLUMN, item_id=column_id)
        for column_id in ids:
            untag_attributes_of_column(column_id, pii_id)
