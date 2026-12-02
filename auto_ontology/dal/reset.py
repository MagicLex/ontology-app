# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Per-database reset on the relate store: a database's catalog, its semantic
layer, or both, and their vectors.

What a delete takes with it is :data:`auto_ontology.store.graph_schema.OWNED`,
through :func:`~auto_ontology.store.cypher.delete_nodes`: a Database owns its
Schemas, a Schema its Tables and TermFamilies, a Table its Columns, and every
relationship of a deleted node goes with it. Nothing owns a Term, a
ColumnAttribute or a CustomAnalysis: a catalog reset leaves them without their
links, as the SQL cascade left their rows.

**The graph and the vectors are deleted apart.** The vectors are derived from
the graph (plan D17): each layer has a function for its nodes
(:func:`delete_semantic_graph`, :func:`delete_data_graph`,
:func:`delete_all_graph`) and one that then reconciles its vectors with the
graph bound, which deletes the vectors of the objects that are gone
(:func:`delete_semantic_vectors`, :func:`delete_data_vectors`,
:func:`delete_all_vectors`); :func:`delete_semantic_layer`,
:func:`delete_data_layer` and :func:`delete_all_data` run both, nodes first.
Without vectors bound the second deletes nothing.

**Run outside** :func:`~auto_ontology.store.context.graph_transaction`. The
deletes go in batches of :data:`~auto_ontology.store.cypher.BATCH` nodes, each
committing by itself, so an interrupted reset leaves a smaller graph and
running it again finishes it. Inside a transaction the whole reset is one
commit, and of a large store that can pass relate's 256 MiB WAL record cap;
``CALL { } IN TRANSACTIONS``, the in-statement form of the same batching, is
refused inside one, and is not used here.

Deletes never cross a database: a Term that another database's tables also
reach survives a scoped reset, and so does every CustomAnalysis, which reaches
no table.

The transcript tier (``conversation``, ``conversation_node``,
``conversation_edge``) stays in RonDB and is not ported (plan D30): a reset
here leaves its rows, which the SQL reset deleted with their database.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass

from auto_ontology.store import cypher
from auto_ontology.store.graph_schema import (
    COLUMN_ATTRIBUTE,
    CUSTOM_ANALYSIS,
    DATABASE,
    TERM,
    TERM_FAMILY,
)
from auto_ontology.vectors import bound as bound_vectors
from auto_ontology.vectors import render

logger = logging.getLogger(__name__)

# P1f: entity resolution's NAMES (Column -> Term), the column__names table,
# goes here with no code and no OWNED entry. A Column's or a Term's DETACH
# DELETE takes the relationship and leaves the node at its other end, as the
# column__names cascade from either row did; neither end owns the other. A
# Term that only NAMES reaches, and no table REPRESENTS, belongs to no
# database here: a scoped semantic reset leaves it, an unscoped one deletes it.

#: The labels of the semantic layer an unscoped reset deletes, in the SQL
#: reset's order. ``TextAttribute`` and ``Analysis``, tables nothing wrote,
#: have no label. An ``Acronym`` is a setting and stays.
_SEMANTIC_LABELS = (
    TERM_FAMILY,
    TERM,
    COLUMN_ATTRIBUTE,
    CUSTOM_ANALYSIS,
)


@dataclass
class ResetResult:
    """Summary of what a :func:`delete_all_data` call removed."""

    #: ``None`` when the reset covered every database, matching
    #: ``delete_all_data``'s own optional argument.
    database_name: str | None
    data_rows: int
    semantic_rows: int


def _ids(statement: str, **parameters: object) -> list[str]:
    return [row["id"] for row in cypher.read(statement, **parameters)]


def _table_ids(database_name: str) -> list[str]:
    """The tables of one database."""
    return _ids(
        "MATCH (d:Database {name: $name})\n"
        "MATCH (d)-[:CONTAINS]->(s:Schema)\n"
        "MATCH (s)-[:CONTAINS]->(t:Table)\n"
        "RETURN t.id AS id",
        name=database_name,
    )


def _only_ours(owners: Iterable[str], touched: str, tables: set[str]) -> list[str]:
    """The *owners* every table of which is in *tables*.

    *touched* reads, for ``UNWIND $rows AS id`` owner ids, ``owner`` and
    ``table``: every table each one reaches. An owner reached from *tables*
    has at least one.
    """
    reached: dict[str, set[str]] = {owner: set() for owner in owners}
    for row in cypher.read_rows(touched, sorted(reached)):
        reached[row["owner"]].add(row["table"])
    return sorted(owner for owner, found in reached.items() if found <= tables)


def _scoped_semantic_ids(database_name: str) -> list[tuple[str, list[str]]]:
    """``(label, ids)`` of the semantic nodes belonging to one database.

    Each reaches a database by its own path: a TermFamily through its Schema,
    a Term through the tables that represent it, a ColumnAttribute through its
    ``table_id``. A Term belongs to it only when every table that represents
    it is this database's: one another database reaches is that database's
    too.
    """
    tables = _table_ids(database_name)
    ours = set(tables)
    doomed = [
        (
            TERM_FAMILY,
            _ids(
                "MATCH (d:Database {name: $name})\n"
                "MATCH (d)-[:CONTAINS]->(s:Schema)\n"
                "MATCH (s)-[:CONTAINS]->(f:TermFamily)\n"
                "RETURN f.id AS id",
                name=database_name,
            ),
        ),
        (
            TERM,
            _only_ours(
                (
                    row["id"]
                    for row in cypher.read_rows(
                        "UNWIND $rows AS id\n"
                        "MATCH (t:Table) WHERE t.id = id\n"
                        "MATCH (t)-[:REPRESENTS]->(m:Term)\n"
                        "RETURN DISTINCT m.id AS id",
                        tables,
                    )
                ),
                "UNWIND $rows AS id\n"
                "MATCH (m:Term) WHERE m.id = id\n"
                "MATCH (t:Table)-[:REPRESENTS]->(m)\n"
                "RETURN m.id AS owner, t.id AS table",
                ours,
            ),
        ),
        (
            COLUMN_ATTRIBUTE,
            [
                row["id"]
                for row in cypher.read_rows(
                    "UNWIND $rows AS id\n"
                    "MATCH (a:ColumnAttribute) WHERE a.table_id = id\n"
                    "RETURN a.id AS id",
                    tables,
                )
            ],
        ),
    ]
    return doomed


def delete_semantic_graph(database_name: str | None = None) -> int:
    """Delete the semantic nodes of one database, or of every database, and
    return how many went. The catalog stays.

    Scoped, it deletes the database's TermFamilies, ColumnAttributes, and the
    Terms only it reaches (see :func:`_scoped_semantic_ids`); every id is read
    before anything is deleted, since deleting a Term takes the
    ``REPRESENTS`` that scoped it. Unscoped, it deletes every node of those
    labels and every CustomAnalysis.

    Run outside ``graph_transaction()``: see the module.
    """
    if database_name is None:
        doomed = [
            (label, _ids(f"MATCH (n:{label}) RETURN n.id AS id"))
            for label in _SEMANTIC_LABELS
        ]
    else:
        doomed = _scoped_semantic_ids(database_name)
    deleted = sum(cypher.delete_nodes(label, ids) for label, ids in doomed)
    logger.info(
        "delete_semantic_layer: removed %d semantic nodes for database %s",
        deleted,
        database_name or "<all>",
    )
    return deleted


#: The kinds of vectors of each layer.
SEMANTIC_KINDS = (
    render.TERM,
    render.COLUMN_ATTRIBUTE,
    render.CUSTOM_ANALYSIS,
)
DATA_KINDS = (render.TABLE, render.COLUMN)


def _reconcile(kinds: tuple[str, ...], layer: str, database_name: str | None) -> int:
    found = bound_vectors.reconcile(kinds)
    deleted = 0 if found is None else found.deleted
    logger.info(
        "%s: removed %d vectors after the reset of database %s",
        layer,
        deleted,
        database_name or "<all>",
    )
    return deleted


def delete_semantic_vectors(database_name: str | None = None) -> int:
    """Reconcile the semantic layer's vectors with the graph once its nodes
    are deleted, of one database or of all, and return how many vectors went:
    none without vectors bound."""
    return _reconcile(SEMANTIC_KINDS, "delete_semantic_layer", database_name)


def delete_semantic_layer(database_name: str | None = None) -> int:
    """Delete semantic nodes and their embeddings. The catalog survives.

    Unscoped, the suggested questions are part of what goes, and only the
    compile job suggests them again.

    Returns the number of **vectors** deleted, not nodes: the caller reports
    it as "embeddings removed". The node count is logged. Runs
    :func:`delete_semantic_graph` and then :func:`delete_semantic_vectors`.
    """
    delete_semantic_graph(database_name)
    return delete_semantic_vectors(database_name)


def delete_data_graph(database_name: str | None = None) -> int:
    """Delete one database's catalog, or every database's; return how many
    Database nodes went.

    The Database takes its Schemas, Tables, Columns and TermFamilies, and
    every relationship of them: keys, ``REPRESENTS``, ``HAS_ATTRIBUTE``,
    ``SEMANTIC_FK``, ``MEMBER_OF``, tags and zones. Terms and attributes
    stay, unlinked.

    Run outside ``graph_transaction()``: see the module.
    """
    if database_name is None:
        databases = _ids("MATCH (d:Database) RETURN d.id AS id")
    else:
        databases = _ids(
            "MATCH (d:Database {name: $name}) RETURN d.id AS id", name=database_name
        )
    deleted = cypher.delete_nodes(DATABASE, databases)
    logger.info(
        "delete_data_layer: removed %d databases for database %s",
        deleted,
        database_name or "<all>",
    )
    return deleted


def delete_data_vectors(database_name: str | None = None) -> int:
    """Reconcile the catalog's vectors with the graph once its nodes are
    deleted, of one database or of all, and return how many vectors went:
    none without vectors bound."""
    return _reconcile(DATA_KINDS, "delete_data_layer", database_name)


def delete_data_layer(database_name: str | None = None) -> int:
    """Delete a database's catalog and its vectors, and return the number of
    vectors deleted. Runs :func:`delete_data_graph` and then
    :func:`delete_data_vectors`."""
    delete_data_graph(database_name)
    return delete_data_vectors(database_name)


def delete_all_graph(database_name: str | None = None) -> None:
    """Delete every node of a database, both layers: the semantic layer
    first, since it is scoped through the catalog's ``REPRESENTS``, which
    the catalog delete takes. Run again after an interruption,
    it finishes the job.

    Run outside ``graph_transaction()``: see the module.
    """
    delete_semantic_graph(database_name)
    delete_data_graph(database_name)


def delete_all_vectors(database_name: str | None = None) -> ResetResult:
    """Reconcile both layers' vectors with the graph once a database's nodes
    are deleted (:func:`delete_all_graph`), and say how many went."""
    result = ResetResult(
        database_name=database_name,
        semantic_rows=delete_semantic_vectors(database_name),
        data_rows=delete_data_vectors(database_name),
    )
    logger.info(
        "delete_all_data: removed %d vector rows for database %s "
        "(%d data, %d semantic)",
        result.data_rows + result.semantic_rows,
        database_name,
        result.data_rows,
        result.semantic_rows,
    )
    return result


def delete_all_data(database_name: str | None = None) -> ResetResult:
    """Delete every trace of a database, both layers and their vectors:
    :func:`delete_all_graph`, then :func:`delete_all_vectors`.

    The semantic layer is user-authored, so nothing recompiles it; a reset
    that stopped after the semantic pass has still lost it.
    """
    delete_all_graph(database_name)
    return delete_all_vectors(database_name)
