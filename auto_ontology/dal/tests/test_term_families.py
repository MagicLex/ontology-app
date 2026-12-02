# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The term family reads and the replace write, against a real store."""

from __future__ import annotations

import pytest

from auto_ontology.dal import term_families as tf
from auto_ontology.dal.tests.builders import Ontology
from auto_ontology.infra.mysql import store_configured

pytestmark = pytest.mark.skipif(not store_configured(), reason="MYSQL_* not set")


class Database:
    """One database with one schema; tables get a Term and named columns."""

    def __init__(self, ontology: Ontology, label: str) -> None:
        self.ontology = ontology
        self.prefix = ontology.prefix
        self.name = f"{self.prefix}-{label}"
        self.id = ontology.database(self.name)
        self.schema = ontology.schema(self.id, "dw")
        self.columns: dict[str, str] = {}
        self._terms: dict[str, str] = {}

    def table(self, name: str, columns: list[str], *, term: bool = True) -> str:
        table_id = self.ontology.table(self.schema, name)
        # Made out of order, so the ordinal sort is what the read relies on.
        for position, column in reversed(list(enumerate(columns, start=1))):
            self.columns[f"{name}.{column}"] = self.ontology.column(
                table_id, column, ordinal_position=position
            )
        if term:
            self._terms[table_id] = self.ontology.term(
                f"{self.prefix}-{self.name}-{name}", represents=[table_id]
            )
        return table_id

    def term_of(self, table_id: str) -> str:
        return self._terms[table_id]

    def fk(self, source: str, target: str) -> None:
        self.ontology.foreign_key(self.columns[source], self.columns[target])


@pytest.fixture
def world(ontology: Ontology):
    def make(label: str) -> Database:
        return Database(ontology, label)

    return make


def _pairs(rows: list[dict]) -> set[tuple[str, str, str]]:
    return {(r["source_column"], r["target_column"], r["origin"]) for r in rows}


def test_candidates_carry_columns_in_ordinal_order(world) -> None:
    db = world("shop")
    rooms = db.table("OLD_ROOMS", ["ROOM_ID", "BUILDING_ID", "FLOOR"])
    db.table("NO_TERM", ["ID"], term=False)

    rows = tf.fetch_family_candidates(db.name)

    assert [(r["table_id"], r["columns"]) for r in rows] == [
        (rooms, ["ROOM_ID", "BUILDING_ID", "FLOOR"])
    ]
    assert rows[0]["schema_id"] == db.schema
    assert rows[0]["term_id"] == db.term_of(rooms)


def test_edges_are_the_declared_keys(world) -> None:
    db = world("shop")
    db.table("ROOMS", ["ROOM_ID", "BUILDING_ID", "STAFF_ID"])
    db.table("BUILDING", ["BUILDING_ID"])
    db.table("STAFF", ["STAFF_ID"])

    db.fk("ROOMS.BUILDING_ID", "BUILDING.BUILDING_ID")

    assert _pairs(tf.fetch_family_edges(db.name)) == {
        ("BUILDING_ID", "BUILDING_ID", "fk"),
    }


def test_edges_stay_inside_the_database(world) -> None:
    shop, warehouse = world("shop"), world("warehouse")
    shop.table("ROOMS", ["BUILDING_ID"])
    warehouse.table("BUILDING", ["BUILDING_ID"])
    # Ingestion records keys within one database; a key across two is
    # written directly.
    shop.ontology.foreign_key_across(
        shop.columns["ROOMS.BUILDING_ID"], warehouse.columns["BUILDING.BUILDING_ID"]
    )

    assert tf.fetch_family_edges(shop.name) == []
    assert tf.fetch_family_edges(warehouse.name) == []


def _families(database: Database) -> dict[str, set[tuple[str, str]]]:
    """``{prefix: {(term id, base name)}}`` of the families of *database*."""
    out: dict[str, set[tuple[str, str]]] = {}
    for row in tf.fetch_table_families(database.name):
        out.setdefault(row["prefix"], set()).add(
            (database.term_of(row["table_id"]), row["base_name"])
        )
    return out


def test_replace_swaps_out_the_previous_families(world) -> None:
    shop, warehouse = world("shop"), world("warehouse")
    old = shop.term_of(shop.table("OLD_ROOMS", ["ID"]))
    new = shop.term_of(shop.table("NEW_ROOMS", ["ID"]))
    theirs = warehouse.term_of(warehouse.table("V1_STOCK", ["ID"]))
    tf.replace_term_families(
        warehouse.name, [(warehouse.schema, "V1", {theirs: "STOCK"})]
    )

    assert (
        tf.replace_term_families(shop.name, [(shop.schema, "OLD", {old: "ROOMS"})]) == 1
    )
    linked = tf.replace_term_families(
        shop.name,
        [(shop.schema, "NEW", {new: "ROOMS"}), (shop.schema, "OLD", {})],
    )

    assert linked == 1
    assert _families(shop) == {"NEW": {(new, "ROOMS")}}
    assert _families(warehouse) == {"V1": {(theirs, "STOCK")}}


def test_replace_with_the_stored_families_changes_nothing(world) -> None:
    """Finding F4: a compile with nothing changed found the same families and
    recreated them under new ids, a change to publish."""
    from auto_ontology.store import changes

    shop = world("shop")
    old = shop.term_of(shop.table("OLD_ROOMS", ["ID"]))
    new = shop.term_of(shop.table("NEW_ROOMS", ["ID"]))
    families = [(shop.schema, "ROOMS", {old: "OLD", new: "NEW"})]
    tf.replace_term_families(shop.name, families)
    stored = tf.fetch_table_families(shop.name)

    start = changes.mark()
    assert tf.replace_term_families(shop.name, families) == 2
    assert changes.since(start) == changes.Changes()
    assert tf.fetch_table_families(shop.name) == stored

    assert (
        tf.replace_term_families(shop.name, [(shop.schema, "ROOMS", {old: "OLD"})]) == 1
    )
    assert changes.since(start).graph
    assert _families(shop) == {"ROOMS": {(old, "OLD")}}


def test_table_families_map_tables_through_their_terms(world) -> None:
    shop, warehouse = world("shop"), world("warehouse")
    old_rooms = shop.table("OLD_ROOMS", ["ID"])
    new_rooms = shop.table("NEW_ROOMS", ["ID"])
    shop.table("HOTELS", ["ID"])
    stock = warehouse.table("V1_STOCK", ["ID"])
    tf.replace_term_families(
        shop.name,
        [
            (shop.schema, "OLD", {shop.term_of(old_rooms): "ROOMS"}),
            (shop.schema, "NEW", {shop.term_of(new_rooms): "ROOMS"}),
        ],
    )
    tf.replace_term_families(
        warehouse.name, [(warehouse.schema, "V1", {warehouse.term_of(stock): "STOCK"})]
    )

    rows = tf.fetch_table_families(shop.name)

    assert {(r["table_id"], r["base_name"]) for r in rows} == {
        (old_rooms, "ROOMS"),
        (new_rooms, "ROOMS"),
    }
    assert len({r["family_id"] for r in rows}) == 2
