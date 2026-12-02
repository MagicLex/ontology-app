# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What compile writes back to the feature groups (plan D44)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import pytest

from auto_ontology.dal.tests.builders import Ontology
from auto_ontology.hopsworks.descriptions import write_back
from auto_ontology.hopsworks.feature_groups import Feature
from auto_ontology.hopsworks.tests.fakes import STORE, FakeFeatureStore, cached_group


@pytest.fixture
def catalog() -> Ontology:
    ontology = Ontology()
    database = ontology.database(STORE)
    schema = ontology.schema(database, "feature_groups")
    for name in ("orders", "tagged"):
        table = ontology.table(
            schema,
            name,
            feature_group=name,
            feature_group_version=1,
            feature_group_id=1,
            feature_store=STORE,
        )
        ontology.column(table, "id", description="The order's number " * 20)
        ontology.column(table, "status", description="Where the order is")
        ontology.column(table, "note")
        ontology.term(name.title(), represents=[table], description=f"An {name} row")
    return ontology


def test_empty_descriptions_are_filled_and_written_ones_kept(catalog: Ontology) -> None:
    store = FakeFeatureStore()
    orders = cached_group(
        "orders", columns=(("id", "bigint"), ("status", "varchar"), ("note", "varchar"))
    )
    store.add(
        replace(
            orders,
            features=(
                orders.features[0],
                replace(orders.features[1], description="Set in Hopsworks"),
                orders.features[2],
            ),
        )
    )
    store.add(cached_group("tagged", description="Already described"))
    store.refuse_descriptions.add("tagged")

    assert write_back(STORE, store) == (1, 1)

    ((_, name, description, features),) = [
        call for call in store.calls if call[0] == "write_descriptions"
    ]
    assert (name, description) == ("orders", "An orders row")
    # A feature with a description keeps it, a column without one gives none,
    # and a description is cut to what Hopsworks takes.
    assert list(features) == ["id"]
    assert len(features["id"]) <= 256 and features["id"].endswith("...")
    assert [f.description for f in store.groups[("orders", 1)].features][1] == (
        "Set in Hopsworks"
    )


def test_a_feature_group_with_every_description_is_not_written(
    catalog: Ontology,
) -> None:
    store = FakeFeatureStore()
    store.add(cached_group("orders", description="Kept", columns=(("id", "bigint"),)))
    store.add(
        replace(
            store.groups[("orders", 1)],
            features=(Feature("id", "bigint", description="Kept too", primary=True),),
        )
    )
    assert write_back(STORE, store) == (0, 0)
    assert store.calls == []


# region What a document gives replaces what compile wrote (HWORKS-3942 plan D5)

GENERATED = "The state the order is in."
STATED = "Delivered, Shipped or Cancelled: where the order is."
TERM = "One row per sales order."
TABLE_STATED = "One row per sales order: who ordered, when and its status."
PERSON = "Order status as the sales team uses it."
ATTRIBUTE = "How the order came in."
CHANNEL = "Web, phone or shop: how the customer ordered."


@dataclass
class Sales:
    """The feature group ``sales`` in Hopsworks, its table and the columns
    ``status`` (described by compile) and ``channel`` (by its column
    attribute) in the graph, and its Term."""

    store: FakeFeatureStore
    table: str
    columns: dict[str, str]

    def compile(self) -> tuple[int, int]:
        return write_back(STORE, self.store)

    def hopsworks(self, column: str = "status") -> tuple[str | None, str | None]:
        """The feature group's description and its feature ``column``'s."""
        info = self.store.groups[("sales", 1)]
        (feature,) = [f for f in info.features if f.name == column]
        return info.description, feature.description

    def person_writes_in_hopsworks(self, text: str) -> None:
        info = self.store.groups[("sales", 1)]
        self.store.add(
            replace(
                info,
                features=tuple(
                    replace(f, description=text) if f.name == "status" else f
                    for f in info.features
                ),
            )
        )

    def ingest(self) -> None:
        """What ingest takes of Hopsworks' descriptions into the graph."""
        from auto_ontology.catalog.store.schemas import replace_descriptions
        from auto_ontology.store import graph_schema

        info = self.store.groups[("sales", 1)]
        replace_descriptions(graph_schema.TABLE, {self.table: info.description})
        replace_descriptions(
            graph_schema.COLUMN,
            {
                self.columns[f.name]: f.description
                for f in info.features
                if f.name in self.columns
            },
        )

    def document(self, columns: dict[str, str], table: str | None = None) -> None:
        """A document's dictionary describes ``columns`` (name to text), and
        the table: the document's whole extraction."""
        from auto_ontology.dal import documents as graph
        from auto_ontology.documents.items import (
            Citation,
            DescriptionItem,
            Extraction,
        )
        from auto_ontology.documents.model import document_id
        from auto_ontology.documents.writes import DocumentInfo, build

        found = [
            DescriptionItem(
                self.table,
                self.columns[name],
                "sales",
                name,
                text,
                Citation("p1", text),
            )
            for name, text in columns.items()
        ]
        if table is not None:
            found.append(
                DescriptionItem(
                    self.table, None, "sales", None, table, Citation("p1", table)
                )
            )
        path = "Resources/docs/handbook.md"
        info = DocumentInfo(document_id(path), path, "handbook.md", ("glossary",), "h")
        snapshot = graph.snapshot()
        graph.write_document(build(info, Extraction(descriptions=found), snapshot), 2)

    def graph(self, column: str = "status") -> tuple[Any, Any]:
        """The column's description and where it came from."""
        from auto_ontology.store import cypher

        (row,) = cypher.read(
            "MATCH (c:Column {id: $id}) RETURN c.description AS description,\n"
            "  c.description_origin AS origin",
            id=self.columns[column],
        )
        return row["description"], row["origin"]

    def unrecord(self) -> None:
        """As compile left a system before it recorded what it wrote."""
        from auto_ontology.store import cypher

        cypher.write(
            "MATCH (n) WHERE n.id IN $ids SET n.written_description = null",
            ids=[self.table, *self.columns.values()],
        )


@pytest.fixture
def sales() -> Sales:
    """A first build's compile: the Term's, the generated and the column
    attribute's descriptions written to a feature group that had none."""
    from auto_ontology.dal.datasources import store_column_descriptions

    ontology = Ontology()
    schema = ontology.schema(ontology.database(STORE), "feature_groups")
    table = ontology.table(
        schema,
        "sales",
        feature_group="sales",
        feature_group_version=1,
        feature_group_id=2,
        feature_store=STORE,
    )
    columns = {name: ontology.column(table, name) for name in ("status", "channel")}
    term = ontology.term("Sale", represents=[table], description=TERM)
    ontology.attribute(
        "Channel", term_id=term, column_id=columns["channel"], description=ATTRIBUTE
    )
    assert store_column_descriptions(table, {"status": GENERATED}) == [
        columns["status"]
    ]
    store = FakeFeatureStore()
    store.add(
        cached_group(
            "sales",
            columns=(("id", "bigint"), ("status", "varchar"), ("channel", "varchar")),
        )
    )
    found = Sales(store, table, columns)
    assert found.compile() == (1, 0)
    assert found.hopsworks() == (TERM, GENERATED)
    assert found.hopsworks("channel")[1] == ATTRIBUTE
    return found


def test_a_documents_description_replaces_the_generated_one_in_hopsworks(
    sales: Sales,
) -> None:
    sales.document({"status": STATED}, TABLE_STATED)
    assert sales.graph() == (STATED, "document")

    assert sales.compile() == (1, 0)

    assert sales.hopsworks() == (TABLE_STATED, STATED)
    sales.ingest()
    assert sales.graph() == (STATED, "document")
    assert sales.compile() == (0, 0)


def test_ingest_before_the_compile_keeps_the_documents_description(
    sales: Sales,
) -> None:
    """The first build's order with an ingest between the documents job
    and the compile it starts: Hopsworks still holds compile's text."""
    sales.document({"status": STATED}, TABLE_STATED)

    sales.ingest()

    assert sales.graph() == (STATED, "document")
    sales.compile()
    assert sales.hopsworks() == (TABLE_STATED, STATED)


def test_a_persons_text_in_hopsworks_is_kept_and_taken_by_ingest(
    sales: Sales,
) -> None:
    sales.person_writes_in_hopsworks(PERSON)
    sales.document({"status": STATED})

    assert sales.compile() == (0, 0)

    assert sales.hopsworks() == (TERM, PERSON)
    sales.ingest()
    assert sales.graph() == (PERSON, None)


def test_a_certified_description_is_kept_and_no_documents_replaces_it(
    sales: Sales,
) -> None:
    from auto_ontology.dal.datasources import patch_catalog_node

    certified = "The order's status, as certified."
    patch_catalog_node(
        sales.columns["status"],
        {"description": certified, "description_certified": True},
    )
    sales.document({"status": STATED})
    assert sales.graph() == (certified, None)

    sales.compile()

    assert sales.hopsworks()[1] == certified
    sales.ingest()
    assert sales.graph() == (certified, None)


def test_a_changed_documents_description_replaces_its_last_one(sales: Sales) -> None:
    sales.document({"status": STATED})
    sales.compile()
    newer = "Delivered, Shipped, Returned or Cancelled."

    sales.document({"status": newer})
    sales.ingest()

    assert sales.graph() == (newer, "document")
    sales.compile()
    assert sales.hopsworks()[1] == newer


def test_compiles_text_written_before_it_was_recorded_is_still_its_own(
    sales: Sales,
) -> None:
    """A system whose compile wrote the generated, the attribute's and the
    Term's text before the app recorded what it wrote."""
    sales.unrecord()
    sales.document({"status": STATED, "channel": CHANNEL}, TABLE_STATED)

    sales.ingest()
    sales.compile()

    assert sales.hopsworks() == (TABLE_STATED, STATED)
    assert sales.hopsworks("channel")[1] == CHANNEL
    assert sales.graph("channel") == (CHANNEL, "document")


# endregion
