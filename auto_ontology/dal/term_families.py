# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Term families: the reads detection needs, and the one write that stores them.

Detection itself is in ``auto_ontology.semantic.term_families``; nothing here
decides what a family is. A family is a ``TermFamily`` node under its
``Schema`` (``CONTAINS``), and a member Term has a ``MEMBER_OF`` relationship
to it carrying its ``base_name``.

The RonDB module's ``attribute_family_prefix`` returned a correlated SQL
subquery; a statement that needs an attribute's family prefix reads
:data:`ATTRIBUTE_FAMILY_PREFIXES` with the attribute and takes the smallest
(plan D18).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import relate

from auto_ontology.dal.types import new_id
from auto_ontology.store import cypher, graph_schema
from auto_ontology.store.context import graph_transaction

#: Cypher for the prefixes of the families the Term of a bound
#: ColumnAttribute ``a`` belongs to; SQL took the smallest.
ATTRIBUTE_FAMILY_PREFIXES = (
    "[(a)-[:PROPERTY_OF]->(:Term)-[:MEMBER_OF]->(f:TermFamily) | f.prefix]"
)

_FAMILY = graph_schema.node(graph_schema.TERM_FAMILY)

#: The tables ``x`` of the database ``$database_name``, with ``d`` and ``s``.
_DATABASE_TABLES = (
    "MATCH (d:Database {name: $database_name})\n"
    "MATCH (d)-[:CONTAINS]->(s:Schema)\n"
    "MATCH (s)-[:CONTAINS]->(x:Table)\n"
)


def fetch_family_candidates(database_name: str) -> list[dict[str, Any]]:
    """One row per (table, Term) of *database_name*, with the table's columns.

    Rows carry ``table_id``, ``schema_id``, ``table_name``, ``term_id`` and
    ``columns``, the column names in ordinal order, a column without a
    position last, ties by id. By table name, then Term id, then table id. A
    table without a Term is absent: a family links Terms.
    """
    rows = cypher.read(
        f"{_DATABASE_TABLES}"
        "MATCH (x)-[:REPRESENTS]->(t:Term)\n"
        "RETURN x.id AS table_id, x.schema_id AS schema_id,\n"
        "  x.name AS table_name, t.id AS term_id\n"
        "ORDER BY table_name, term_id, table_id",
        database_name=database_name,
    )
    columns: dict[str, list[tuple[bool, int, str, str]]] = {}
    for column in cypher.read_rows(
        "UNWIND $rows AS table_id\n"
        "MATCH (x:Table {id: table_id})\n"
        "MATCH (x)-[:CONTAINS]->(c:Column)\n"
        "RETURN table_id, c.name AS name, c.ordinal_position AS position,\n"
        "  c.id AS id",
        sorted({row["table_id"] for row in rows}),
    ):
        position = column["position"]
        columns.setdefault(column["table_id"], []).append(
            (position is None, position or 0, column["id"], column["name"])
        )
    for row in rows:
        row["columns"] = [
            entry[3] for entry in sorted(columns.get(row["table_id"], []))
        ]
    return rows


def fetch_family_edges(database_name: str) -> list[dict[str, Any]]:
    """The declared foreign keys between the tables of *database_name*,
    column to column (``origin="fk"``).

    Rows carry ``source_table_id``, ``source_column``, ``target_table_id``,
    ``target_column`` and ``origin``, each once. Both ends are in
    *database_name*.
    """
    tables = {
        row["id"]
        for row in cypher.read(
            f"{_DATABASE_TABLES}RETURN x.id AS id", database_name=database_name
        )
    }
    # The far end's table is kept by id here: one lookup per edge fewer.
    ends = (
        "RETURN x.id AS source_table_id, c.name AS source_column,\n"
        "  o.table_id AS target_table_id, o.name AS target_column"
    )
    keys = [
        row
        for row in cypher.read(
            f"{_DATABASE_TABLES}"
            "MATCH (x)-[:CONTAINS]->(c:Column)\n"
            "MATCH (c)-[:FOREIGN_KEY]->(o:Column)\n"
            f"{ends}",
            database_name=database_name,
        )
        if row["target_table_id"] in tables
    ]
    found: dict[tuple[str, ...], dict[str, Any]] = {}

    def keep(row: Mapping[str, Any], origin: str) -> None:
        edge = {
            "source_table_id": row["source_table_id"],
            "source_column": row["source_column"],
            "target_table_id": row["target_table_id"],
            "target_column": row["target_column"],
            "origin": origin,
        }
        found.setdefault(tuple(edge.values()), edge)

    def by_ends(row: Mapping[str, Any]) -> tuple[str, ...]:
        return (
            row["source_table_id"],
            row["source_column"],
            row["target_table_id"],
            row["target_column"],
        )

    for row in sorted(keys, key=by_ends):
        keep(row, "fk")
    return list(found.values())


def fetch_table_families(database_name: str) -> list[dict[str, Any]]:
    """One row per family membership of a Term a table of *database_name*
    represents: ``table_id``, ``family_id``, ``prefix`` and ``base_name``, by
    table id, then family id. A table none of whose Terms is in a family is
    absent."""
    rows = cypher.read(
        f"{_DATABASE_TABLES}"
        "MATCH (x)-[:REPRESENTS]->(t:Term)\n"
        "MATCH (t)-[m:MEMBER_OF]->(f:TermFamily)\n"
        "RETURN x.id AS table_id, f.id AS family_id, f.prefix AS prefix,\n"
        "  m.base_name AS base_name, t.id AS term_id\n"
        "ORDER BY table_id, family_id, term_id",
        database_name=database_name,
    )
    for row in rows:
        del row["term_id"]
    return rows


def replace_term_families(
    database_name: str,
    families: Iterable[tuple[str, str, Mapping[str, str]]],
) -> int:
    """Replace every family of *database_name* with *families*, and return
    the number of Terms linked.

    Each family is ``(schema_id, prefix, {term_id: base_name})``; one without
    members is skipped. Families that are the stored ones are left as they
    are, ids and provenance included. The delete and the writes are one
    transaction, so a reader sees the old families or the new ones. Raises
    ``relate.IntegrityError``, writing nothing, when a schema or a Term does
    not exist, two families share a schema and a prefix, or a Term would be in
    two families, as the SQL keys did.
    """
    wanted = [(s, p, dict(m)) for s, p, m in families if m]
    linked = 0
    with graph_transaction():
        if _stored_families(database_name) == _comparable(wanted):
            return sum(len(members) for _, _, members in wanted)
        stale = cypher.read(
            "MATCH (d:Database {name: $database_name})\n"
            "MATCH (d)-[:CONTAINS]->(s:Schema)\n"
            "MATCH (s)-[:CONTAINS]->(f:TermFamily)\n"
            "RETURN f.id AS id",
            database_name=database_name,
        )
        cypher.delete_nodes(graph_schema.TERM_FAMILY, [row["id"] for row in stale])
        for schema_id, prefix, members in wanted:
            created = cypher.write(
                "MATCH (s:Schema {id: $schema_id})\n"
                f"CREATE (f:{graph_schema.TERM_FAMILY}) SET f = $props SET f += $prov\n"
                "CREATE (s)-[c:CONTAINS]->(f) SET c += $prov\n"
                "RETURN f.id AS id",
                schema_id=schema_id,
                props=_FAMILY.created(
                    {"id": new_id(), "schema_id": schema_id, "prefix": prefix}
                ),
            )
            if not created:
                raise relate.IntegrityError(f"no schema {schema_id!r} for a family")
            members_rows = [
                {"term_id": term_id, "base_name": base}
                for term_id, base in members.items()
            ]
            joined = cypher.write_rows(
                "UNWIND $rows AS row\n"
                "MATCH (t:Term {id: row.term_id})\n"
                "MATCH (f:TermFamily {id: $family_id})\n"
                "WITH t, f, row, COUNT { (t)-[:MEMBER_OF]->(:TermFamily) } AS held\n"
                "CREATE (t)-[m:MEMBER_OF]->(f)\n"
                "SET m.base_name = row.base_name SET m += $prov\n"
                "RETURN t.id AS term_id, held",
                members_rows,
                family_id=created[0]["id"],
            )
            already = sorted(row["term_id"] for row in joined if row["held"])
            if already or len(joined) != len(members_rows):
                missing = sorted(set(members) - {row["term_id"] for row in joined})
                raise relate.IntegrityError(
                    f"terms in another family {already}, missing terms {missing}"
                )
            linked += len(members_rows)
    return linked


Comparable = list[tuple[str, str, list[tuple[str, str]]]]


def _comparable(families: Iterable[tuple[str, str, Mapping[str, str]]]) -> Comparable:
    return sorted(
        (schema_id, prefix, sorted(members.items()))
        for schema_id, prefix, members in families
    )


def _stored_families(database_name: str) -> Comparable:
    found: dict[str, tuple[str, str, dict[str, str]]] = {}
    for row in cypher.read(
        "MATCH (d:Database {name: $database_name})\n"
        "MATCH (d)-[:CONTAINS]->(s:Schema)\n"
        "MATCH (s)-[:CONTAINS]->(f:TermFamily)\n"
        "OPTIONAL MATCH (t:Term)-[m:MEMBER_OF]->(f)\n"
        "RETURN f.id AS id, s.id AS schema_id, f.prefix AS prefix,\n"
        "  t.id AS term_id, m.base_name AS base_name",
        database_name=database_name,
    ):
        family = found.setdefault(row["id"], (row["schema_id"], row["prefix"], {}))
        if row["term_id"] is not None:
            family[2][row["term_id"]] = row["base_name"]
    return _comparable(found.values())
