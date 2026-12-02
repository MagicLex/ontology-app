# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Test fixtures built through the public surface of the data-access layer
(plan D18, part 4).

Every builder writes through a public function of ``auto_ontology.dal`` or
``auto_ontology.catalog.store``, into the graph the test is bound to. The ids
it returns are what the store made.

A state no single public function makes is reached the way the product
reaches it, with the function that makes it named at the builder:

  a Term that represents no table
                  the Term is made on a table that is then deleted
                  (``catalog.store.db.delete_table``)
  a Term that represents several tables, a further table of a Term, a
  second column of an attribute, an attribute whose ``term_name`` is an
  earlier name of its Term, a foreign key across databases
                  written directly (:meth:`Ontology._link`), as the model
                  import that was their only writer wrote them before plan
                  revision 6 removed it
  an attribute no column has
                  the attribute is merged onto a column that is then deleted
                  (``catalog.store.db.delete_columns_batch``), as a re-ingest
                  that drops a column leaves it
  a semantic foreign key left out of join paths
                  another column of the same table is chosen as the join
                  default (``attributes.set_semantic_fk_join_default``) and
                  then deleted

:class:`Ontology` records what it built, which goes with the test's
candidate, discarded unread when the test ends (root ``conftest.py``).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from auto_ontology.catalog.constants import Labels
from auto_ontology.dal.types import new_id

#: What a builder gives a column when the test names no type.
DEFAULT_DATATYPE = "text"


def unique_prefix(stem: str = "b") -> str:
    """A name prefix no other test uses: ``<stem>-<8 hex digits>``."""
    return f"{stem}-{uuid.uuid4().hex[:8]}"


@dataclass(frozen=True)
class CatalogPath:
    """Where a catalog node sits, by name: what the import document and the
    foreign-key frame name it by."""

    label: str
    name: str
    parent: str | None
    database: str
    schema: str | None = None
    table: str | None = None


@dataclass
class Ontology:
    """One test's ontology, built through the public functions.

    Every method takes ids and returns the id of what it made. ``prefix`` is
    for the test to name things by; the builders never add it.
    """

    prefix: str = field(default_factory=unique_prefix)
    _paths: dict[str, CatalogPath] = field(default_factory=dict)
    _columns: dict[tuple[str, str], str] = field(default_factory=dict)
    _term_names: dict[str, str] = field(default_factory=dict)

    # ------------------------------------------------------------------
    # The catalog: catalog.store.rows.upsert_row, as ingestion writes it
    # ------------------------------------------------------------------

    def database(self, name: str, **properties: Any) -> str:
        """A database named *name*; *properties* are its other columns
        (``dialect``, ``description``, ``connection``...)."""
        from auto_ontology.catalog.store.rows import upsert_row

        database_id = upsert_row(
            Labels.DB, {"name": name}, {"id": new_id(), "name": name, **properties}
        )
        self._paths[database_id] = CatalogPath(Labels.DB, name, None, name)
        return database_id

    def schema(self, database_id: str, name: str = "public", **properties: Any) -> str:
        from auto_ontology.catalog.store.rows import upsert_row

        schema_id = upsert_row(
            Labels.SCHEMA,
            {"name": name},
            {"id": new_id(), "name": name, **properties},
            parent_id=database_id,
        )
        database = self._paths[database_id].database
        self._paths[schema_id] = CatalogPath(
            Labels.SCHEMA, name, database_id, database, schema=name
        )
        return schema_id

    def table(
        self,
        schema_id: str,
        name: str,
        *,
        columns: Sequence[str] = (),
        **properties: Any,
    ) -> str:
        """A table, and *columns* in it at positions 1, 2, ...; *properties*
        are its other columns (``pk``, ``table_type``, ``description``,
        ``is_junction_table``...)."""
        from auto_ontology.catalog.store.rows import upsert_row

        new = {"id": new_id(), "name": name, **properties}
        table_id = upsert_row(Labels.TABLE, {"id": new["id"]}, new, parent_id=schema_id)
        schema = self._paths[schema_id]
        self._paths[table_id] = CatalogPath(
            Labels.TABLE,
            name,
            schema_id,
            schema.database,
            schema=schema.name,
            table=name,
        )
        for position, column in enumerate(columns, start=1):
            self.column(table_id, column, ordinal_position=position)
        return table_id

    def column(self, table_id: str, name: str, **properties: Any) -> str:
        """A column; *properties* are its other columns (``ordinal_position``,
        ``data_type``, ``description``, ``sample_values``, ``is_unique``...)."""
        from auto_ontology.catalog.store.rows import upsert_row

        new = {"id": new_id(), "name": name, **properties}
        column_id = upsert_row(
            Labels.COLUMN, {"id": new["id"]}, new, parent_id=table_id
        )
        table = self._paths[table_id]
        self._paths[column_id] = CatalogPath(
            Labels.COLUMN,
            name,
            table_id,
            table.database,
            schema=table.schema,
            table=table.name,
        )
        self._columns[(table_id, name)] = column_id
        return column_id

    def column_of(self, table_id: str, name: str) -> str:
        """The id of the column *name* this ontology built in *table_id*."""
        return self._columns[(table_id, name)]

    def path(self, node_id: str) -> CatalogPath:
        """Where a catalog node this ontology built sits."""
        return self._paths[node_id]

    def foreign_key(self, source_column_id: str, target_column_id: str) -> None:
        """A declared foreign key, as ingestion records one
        (``catalog.store.schemas.add_fks``). Both columns are in one
        database."""
        from datetime import UTC, datetime

        from auto_ontology.catalog.store.schemas import add_fks

        source, target = self._paths[source_column_id], self._paths[target_column_id]
        frame = pd.DataFrame(
            [
                {
                    "table_schema": source.schema,
                    "table_name": source.table,
                    "column_name": source.name,
                    "referenced_schema": target.schema,
                    "referenced_table": target.table,
                    "referenced_column": target.name,
                }
            ]
        )
        add_fks(frame, datetime.now(UTC), source.database)

    # ------------------------------------------------------------------
    # Terms and attributes
    # ------------------------------------------------------------------

    def term(
        self,
        name: str,
        *,
        represents: Sequence[str] = (),
        description: str | None = None,
        synonyms: list[str] | None = None,
        fallback_reason: str | None = None,
    ) -> str:
        """A compilation Term named *name* representing the tables
        *represents*.

        One table: ``terms.upsert_table_term``, as compilation writes it.
        None: the same, on a table made for it and then deleted
        (``catalog.store.db.delete_table``), which leaves the Term. Several:
        the Term and its ``REPRESENTS`` written directly
        (:meth:`_link`), since no writer makes that shape any more; the
        Term is ``generated``, with no synonyms.
        """
        if len(represents) > 1:
            assert synonyms is None and fallback_reason is None, (
                "a Term of several tables is written directly: no synonyms or fallback"
            )
            term_id = self._written_term(name, description, represents)
        else:
            table_id = represents[0] if represents else self._scratch_table(name)
            from auto_ontology.dal.terms import upsert_table_term

            made = upsert_table_term(
                name,
                description,  # type: ignore[arg-type]
                table_id,
                synonyms=synonyms,
                fallback_reason=fallback_reason,
            )
            assert made is not None, f"no table {table_id}"
            term_id, persisted = made
            assert persisted == name.strip(), f"{name!r} was stored as {persisted!r}"
            if not represents:
                self._drop_scratch_table(table_id)
        self._term_names[term_id] = name.strip()
        return term_id

    def _scratch_table(self, name: str) -> str:
        """A table to hang a Term on, in the last schema built, or in a
        database of its own when there is none."""
        schemas = [i for i, path in self._paths.items() if path.label == Labels.SCHEMA]
        if schemas:
            schema_id = schemas[-1]
        else:
            database_id = self.database(f"{self.prefix}-scratch")
            schema_id = self.schema(database_id)
        return self.table(schema_id, f"{name}-scratch")

    def _drop_scratch_table(self, table_id: str) -> None:
        from auto_ontology.catalog.store.db import delete_table

        schema = self._paths[table_id].parent
        delete_table(table_id)
        del self._paths[table_id]
        database = self._paths[schema].database  # type: ignore[index]
        if database == f"{self.prefix}-scratch":
            from auto_ontology.dal.reset import delete_data_layer

            delete_data_layer(database)

    def _link(
        self, kind: str, source: str, target: str, pairs: Sequence[tuple[str, str]]
    ) -> None:
        """The *kind* relationships ``(source id, target id)`` of *pairs*,
        stamped, each made only when it is not there."""
        from auto_ontology.store import cypher

        cypher.write_rows(
            "UNWIND $rows AS row\n"
            f"MATCH (a:{source}) WHERE a.id = row[0]\n"
            f"MATCH (b:{target}) WHERE b.id = row[1]\n"
            f"MERGE (a)-[r:{kind}]->(b) ON CREATE SET r += $prov",
            [list(pair) for pair in pairs],
        )

    def _written_term(
        self, name: str, description: str | None, represents: Sequence[str]
    ) -> str:
        from auto_ontology.store import cypher, graph_schema

        term_id = cypher.merge_node(
            graph_schema.node(graph_schema.TERM),
            {"name": name, "description": description or ""},
        )
        self._link(
            graph_schema.REPRESENTS,
            Labels.TABLE,
            graph_schema.TERM,
            [(table_id, term_id) for table_id in represents],
        )
        return term_id

    def term_name(self, term_id: str) -> str:
        return self._term_names[term_id]

    def attribute(
        self,
        name: str,
        *,
        term_id: str,
        column_id: str,
        description: str | None = None,
        datatype: str = DEFAULT_DATATYPE,
    ) -> str:
        """A ColumnAttribute of *term_id* that the column *column_id* has, as
        compilation merges one (``attributes.merge_column_attribute``)."""
        from auto_ontology.dal.attributes import merge_column_attribute

        column = self._paths[column_id]
        assert column.parent is not None
        attribute_id = merge_column_attribute(
            term_name=self._term_names[term_id],
            table_id=column.parent,
            source_column=column.name,
            attr_name=name,
            datatype=datatype,
            description=description,
        )
        assert attribute_id is not None, f"no column {column_id} or term {term_id}"
        return attribute_id

    def orphan_attribute(
        self,
        name: str,
        *,
        term_id: str,
        table_id: str,
        description: str | None = None,
        referred_by: Sequence[str] = (),
    ) -> str:
        """A ColumnAttribute of *term_id* that no column has: merged onto a
        column of *table_id* made for it, which is then deleted, as a
        re-ingest that drops a column leaves its attribute.

        The columns *referred_by* refer to it (:meth:`semantic_fk`), linked
        while its column still places it in their database."""
        from auto_ontology.catalog.store.db import delete_columns_batch

        scratch = self.column(table_id, f"{name}-dropped")
        attribute_id = self.attribute(
            name, term_id=term_id, column_id=scratch, description=description
        )
        for column_id in referred_by:
            self.semantic_fk(column_id, attribute_id)
        delete_columns_batch([scratch])
        return attribute_id

    def termless_attribute(
        self,
        name: str,
        *,
        column_id: str,
        description: str | None = None,
        term_name: str | None = None,
    ) -> str:
        """A ColumnAttribute of no Term that the column *column_id* has.

        Its Term, named *term_name* when given, is made on a table of another
        database, whose semantic reset (``reset.delete_semantic_layer``)
        takes the Term and leaves the attribute, which belongs to its
        column's database; that database's catalog is then deleted
        (``reset.delete_data_layer``). The attribute keeps the Term's name as
        its ``term_name``.
        """
        from auto_ontology.dal.reset import delete_data_layer, delete_semantic_layer

        other = unique_prefix("termless")
        schema_id = self.schema(self.database(other))
        term_id = self.term(
            term_name or f"{other}-term", represents=[self.table(schema_id, other)]
        )
        attribute_id = self.attribute(
            name, term_id=term_id, column_id=column_id, description=description
        )
        delete_semantic_layer(other)
        delete_data_layer(other)
        return attribute_id

    def semantic_fk(
        self, column_id: str, attribute_id: str, *, use_in_join_paths: bool = True
    ) -> None:
        """The column *column_id* refers to the attribute *attribute_id*
        (``attributes.merge_semantic_fk``).

        Left out of join paths: a second column of the same table also
        refers to the attribute, is made the join default
        (``attributes.set_semantic_fk_join_default``) and is deleted, which
        leaves this one unselected.
        """
        from auto_ontology.dal.attributes import (
            merge_semantic_fk,
            set_semantic_fk_join_default,
        )

        assert merge_semantic_fk(column_id, attribute_id), "across databases"
        if use_in_join_paths:
            return
        from auto_ontology.catalog.store.db import delete_columns_batch

        table_id = self._paths[column_id].parent
        assert table_id is not None
        scratch = self.column(table_id, f"{self._paths[column_id].name}-dropped")
        assert merge_semantic_fk(scratch, attribute_id)
        set_semantic_fk_join_default(table_id, attribute_id, scratch)
        delete_columns_batch([scratch])

    def foreign_key_across(self, source_column_id: str, target_column_id: str) -> None:
        """A foreign key whose two columns are in different databases, which
        ingest never records: written directly (:meth:`_link`)."""
        from auto_ontology.store import graph_schema

        self._link(
            graph_schema.FOREIGN_KEY,
            Labels.COLUMN,
            Labels.COLUMN,
            [(source_column_id, target_column_id)],
        )

    def represent(self, term_id: str, table_ids: Sequence[str]) -> None:
        """*table_ids* represent the existing Term *term_id* too, written
        directly (:meth:`_link`). Its links to other tables stay."""
        from auto_ontology.store import graph_schema

        self._link(
            graph_schema.REPRESENTS,
            Labels.TABLE,
            graph_schema.TERM,
            [(table_id, term_id) for table_id in table_ids],
        )

    def attribute_on(self, attribute_id: str, *, term_id: str, column_id: str) -> None:
        """The column *column_id* has the existing attribute *attribute_id*
        too, written directly (:meth:`_link`): no writer gives an attribute a
        second column. *term_id* is the attribute's Term."""
        from auto_ontology.store import graph_schema

        self._link(
            graph_schema.HAS_ATTRIBUTE,
            Labels.COLUMN,
            graph_schema.COLUMN_ATTRIBUTE,
            [(column_id, attribute_id)],
        )

    def attribute_named_for(
        self, name: str, *, term_id: str, column_id: str, term_name: str
    ) -> str:
        """A new ColumnAttribute of *term_id* on *column_id* whose
        ``term_name`` is *term_name*, an earlier name of the Term, written
        directly: a model import of an export taken before the Term was
        renamed left such an attribute. *column_id* has no other attribute."""
        from auto_ontology.store import cypher, graph_schema

        column = self._paths[column_id]
        assert column.parent is not None
        attribute_id = cypher.merge_node(
            graph_schema.node(graph_schema.COLUMN_ATTRIBUTE),
            {
                "name": name,
                "source_column": column.name,
                "term_name": term_name,
                "table_id": column.parent,
            },
        )
        self._link(
            graph_schema.HAS_ATTRIBUTE,
            Labels.COLUMN,
            graph_schema.COLUMN_ATTRIBUTE,
            [(column_id, attribute_id)],
        )
        self._link(
            graph_schema.PROPERTY_OF,
            graph_schema.COLUMN_ATTRIBUTE,
            graph_schema.TERM,
            [(attribute_id, term_id)],
        )
        return attribute_id

    def update_catalog(self, node_id: str, **properties: Any) -> None:
        """Set *properties* on a catalog node this ontology built, as a
        re-ingest that matched it by id does (``catalog.store.rows.upsert_row``
        with ``on_match``): a rename, a profile."""
        from dataclasses import replace

        from auto_ontology.catalog.store.rows import upsert_row

        path = self._paths[node_id]
        upsert_row(path.label, {"id": node_id}, {}, on_match=properties)
        if "name" in properties:
            self._paths[node_id] = replace(path, name=properties["name"])

    def certify_term(self, term_id: str) -> None:
        from auto_ontology.dal.terms import update_term

        assert update_term(term_id, name_certified=True, description_certified=True)

    def certify_attribute(self, attribute_id: str, term_id: str) -> None:
        from auto_ontology.dal.attributes import update_column_attribute

        assert update_column_attribute(attribute_id, term_id, certified=True)

    def custom_analysis(
        self,
        name: str,
        *,
        structured_query: Mapping[str, Any] | None = None,
        description: str | None = None,
    ) -> str:
        """A suggested CustomAnalysis whose semantic-layer query is
        *structured_query* (by default one metric named for the analysis), as
        ``custom_analyses.insert_suggestion`` writes it."""
        from auto_ontology.dal.custom_analyses import insert_suggestion

        query = structured_query or {"metrics": [name.replace(" ", "_")]}
        return insert_suggestion(name, description, query)["id"]

    # ------------------------------------------------------------------
    # Governance and access
    # ------------------------------------------------------------------

    def tag(self, name: str, *, created_by: str | None = None) -> str:
        from auto_ontology.dal.tags import create_tag

        tag_id = create_tag(name=name, created_by=created_by)["id"]
        return tag_id

    def label(
        self, tag_id: str, kind: str, item_id: str, *, by: str | None = None
    ) -> None:
        """*tag_id* on the *kind* object *item_id*, by a person."""
        from auto_ontology.dal.tags import attach_tag

        assert attach_tag(tag_id=tag_id, kind=kind, item_id=item_id, tagged_by=by)

    def rule(
        self,
        name: str,
        *,
        tags: list[str],
        search_term: str = "",
        text_match_option: str = "contains",
        filters: dict[str, Any] | None = None,
        created_by: str = "tester",
    ) -> str:
        from auto_ontology.dal.rules import create_rule

        rule_id = create_rule(
            name=name,
            search_term=search_term,
            text_match_option=text_match_option,
            filters=filters or {},
            tags=tags,
            created_by=created_by,
        )
        return rule_id

    def zone(
        self,
        name: str,
        *,
        items: list[str],
        description: str | None = None,
        color: str = "#000000",
        enabled: bool = True,
    ) -> str:
        from auto_ontology.dal.zones import create_zone, set_zone_enabled

        zone_id = create_zone(
            name=name, description=description, color=color, item_ids=items
        )["id"]
        if not enabled:
            set_zone_enabled(zone_id, False)
        return zone_id

    def group(
        self,
        name: str,
        *,
        users: list[str],
        role: str = "viewer",
        description: str | None = None,
        color: str = "#000000",
    ) -> str:
        from auto_ontology.dal.groups import create_group

        group_id = create_group(
            name=name, description=description, color=color, role=role, user_ids=users
        )["id"]
        return group_id

    def acronym(self, name: str, description: str = "") -> str:
        from auto_ontology.dal.settings import create_acronym

        acronym_id = create_acronym(name, description)["id"]
        return acronym_id


def built(prefix: str | None = None) -> Iterator[Ontology]:
    """An :class:`Ontology`: the body of a fixture (``yield from built()``)."""
    yield Ontology(prefix or unique_prefix())
