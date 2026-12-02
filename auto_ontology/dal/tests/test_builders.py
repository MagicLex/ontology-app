# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The builders the data-access tests stand on make what the public reads
find (:mod:`auto_ontology.dal.tests.builders`)."""

from __future__ import annotations

from auto_ontology.dal import attributes as a
from auto_ontology.dal import custom_analyses as ca
from auto_ontology.dal import datasources as d
from auto_ontology.dal import tags as tg
from auto_ontology.dal import terms as t
from auto_ontology.dal import zones as z
from auto_ontology.dal.tests.builders import Ontology


def _shop(ontology: Ontology) -> tuple[str, str, str, str]:
    """``(database, schema, customers, orders)`` ids."""
    database = ontology.database(f"{ontology.prefix}-shop", dialect="postgres")
    schema = ontology.schema(database)
    customers = ontology.table(schema, "customers", columns=("id", "email"), pk=["id"])
    orders = ontology.table(schema, "orders", columns=("id", "customer_id"))
    return database, schema, customers, orders


def test_the_catalog_is_where_its_reads_look(ontology: Ontology) -> None:
    database, schema, customers, orders = _shop(ontology)

    table = d.fetch_table_by_id(customers)
    columns = d.fetch_columns_for_table(customers)

    assert table is not None and table["name"] == "customers"
    assert table["pk"] == ["id"]
    assert columns is not None
    assert [column["column_name"] for column in columns["columns"]] == ["id", "email"]
    assert d.fetch_schema_ids_for_database(f"{ontology.prefix}-shop") == [schema]


def test_a_foreign_key(ontology: Ontology) -> None:
    _, _, customers, orders = _shop(ontology)
    source = ontology.column_of(orders, "customer_id")
    target = ontology.column_of(customers, "id")

    ontology.foreign_key(source, target)

    declared = {
        row["id"]: row["fk_target_col_id"]
        for row in a.find_unlinked_fk_columns(f"{ontology.prefix}-shop")
    }
    assert declared[source] == target


def test_a_term_of_one_table_of_none_and_of_two(ontology: Ontology) -> None:
    _, _, customers, orders = _shop(ontology)

    one = ontology.term(f"{ontology.prefix}-Customer", represents=[customers])
    none = ontology.term(f"{ontology.prefix}-Loose", description="free")
    two = ontology.term(f"{ontology.prefix}-Party", represents=[customers, orders])

    pairs = t.fetch_term_table_pairs(term_ids=[one, none, two])
    assert sorted((pair["term_id"], pair["table_id"]) for pair in pairs) == sorted(
        [(one, customers), (two, customers), (two, orders)]
    )
    found = t.get_full_term_by_id(none)
    assert found is not None and found["description"] == "free"


def test_attributes_owned_orphaned_and_referred_to(ontology: Ontology) -> None:
    _, _, customers, orders = _shop(ontology)
    term = ontology.term(f"{ontology.prefix}-Customer", represents=[customers])
    owner = ontology.column_of(customers, "id")

    owned = ontology.attribute("customer id", term_id=term, column_id=owner)
    orphan = ontology.orphan_attribute("email", term_id=term, table_id=customers)
    ontology.semantic_fk(ontology.column_of(orders, "customer_id"), owned)

    assert a.find_column_attribute_by_column_id(owner) == owned
    assert a.fetch_column_attribute_column(orphan) is None
    assert a.fetch_column_attribute_column(owned)["id"] == owner  # type: ignore[index]
    assert a.column_participates_in_semantic_fk(
        ontology.column_of(orders, "customer_id")
    )


def test_a_semantic_fk_left_out_of_join_paths(ontology: Ontology) -> None:
    _, _, customers, orders = _shop(ontology)
    term = ontology.term(f"{ontology.prefix}-Customer", represents=[customers])
    owned = ontology.attribute(
        "customer id", term_id=term, column_id=ontology.column_of(customers, "id")
    )

    ontology.semantic_fk(
        ontology.column_of(orders, "customer_id"), owned, use_in_join_paths=False
    )

    groups = a.fetch_semantic_fk_join_groups(f"{ontology.prefix}-shop")
    assert [(row["source_column_id"], row["use_in_join_paths"]) for row in groups] == [
        (ontology.column_of(orders, "customer_id"), False)
    ]


def test_a_suggested_analysis(ontology: Ontology) -> None:
    analysis = ontology.custom_analysis(f"{ontology.prefix}-churn")

    found = ca.get_suggestion(analysis)
    assert found is not None
    assert found["structured_query"] == {"metrics": [f"{ontology.prefix}-churn"]}


def test_tags_and_zones_hang_on_what_they_name(ontology: Ontology) -> None:
    _, _, customers, _ = _shop(ontology)

    tag = ontology.tag(f"{ontology.prefix}-finance")
    ontology.label(tag, tg.TARGET_TABLE, customers, by="tester")
    zone = ontology.zone(f"{ontology.prefix}-sales", items=[customers])

    assert [row["id"] for row in tg.list_tag_targets(tag)] == [customers]
    found = z.get_zone_by_id(zone)
    assert found is not None and found["enabled"]
