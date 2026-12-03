# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The catalog from feature groups, one schema per source (plans D33, D38).

Three sources: one ingested alone, one whose listing failed and so is not
ingested, one that ``ontology.yaml`` no longer names. The others' ids, terms,
tags, keys and descriptions do not change.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from auto_ontology.catalog.feature_groups import ingest_schema, remove_unselected
from auto_ontology.dal.tests.builders import Ontology
from auto_ontology.hopsworks.feature_groups import EXTERNAL, Feature, FeatureGroupInfo
from auto_ontology.hopsworks.sources_stage import ForeignKey, SourceOutcome
from auto_ontology.hopsworks.tests.fakes import STORE, cached_group
from auto_ontology.store import cypher

DATABASE = STORE


def _mounted(
    name: str, columns: list[tuple[str, str]], key: tuple[str, ...], **kw: Any
) -> FeatureGroupInfo:
    return FeatureGroupInfo(
        id=abs(hash(name)) % 10_000,
        name=name,
        version=1,
        feature_store=STORE,
        kind=EXTERNAL,
        features=tuple(
            Feature(n, t, column_name=n.upper(), primary=n in key) for n, t in columns
        ),
        data_source=kw.pop("data_source", "sales_mysql"),
        database="ontmount",
        table=name,
        **kw,
    )


ORDERS = _mounted(
    "sales_orders",
    [("order_id", "bigint"), ("customer_id", "bigint")],
    ("order_id",),
    description="Orders",
)
CUSTOMERS = _mounted(
    "sales_customers",
    [("customer_id", "bigint"), ("name", "varchar(100)")],
    ("customer_id",),
)
LEADS = _mounted(
    "leads",
    [("lead_id", "bigint"), ("account_id", "bigint")],
    ("lead_id",),
    data_source="crm_pg",
)
ACCOUNTS = _mounted(
    "accounts", [("account_id", "bigint")], ("account_id",), data_source="crm_pg"
)


def _sales(*groups: FeatureGroupInfo) -> SourceOutcome:
    return SourceOutcome(
        "sales_mysql",
        {"data_source": "sales_mysql", "tables": "all", "database": None},
        list(groups),
        [
            ForeignKey(
                "sales_orders", ("customer_id",), "sales_customers", ("customer_id",)
            )
        ]
        if CUSTOMERS in groups
        else [],
    )


CRM = SourceOutcome(
    "crm_pg",
    {"data_source": "crm_pg", "tables": ["leads", "accounts"], "database": "crm"},
    [LEADS, ACCOUNTS],
    [ForeignKey("leads", ("account_id",), "accounts", ("account_id",))],
)
PICKED = SourceOutcome(
    "feature_groups",
    {"feature_groups": [{"name": "web_events", "version": 2}]},
    [
        cached_group(
            "web_events",
            2,
            (("event_id", "bigint"), ("url", "varchar")),
            key=("event_id",),
        )
    ],
)


def _catalog() -> dict[tuple[str, ...], dict[str, Any]]:
    """Every table and column of the database by name, with what a re-ingest
    must keep."""
    found: dict[tuple[str, ...], dict[str, Any]] = {}
    for row in cypher.read(
        "MATCH (d:Database {name: $db})-[:CONTAINS]->(s:Schema)\n"
        "MATCH (s)-[:CONTAINS]->(t:Table)\n"
        "RETURN s.name AS schema, t.name AS table, t.id AS id, t.pk AS pk,\n"
        "  t.description AS description, t.table_type AS table_type,\n"
        "  t.feature_group AS feature_group,\n"
        "  t.feature_group_version AS version, t.feature_group_id AS group_id",
        db=DATABASE,
    ):
        found[(row["schema"], row["table"])] = row
    for row in cypher.read(
        "MATCH (d:Database {name: $db})-[:CONTAINS]->(s:Schema)\n"
        "MATCH (s)-[:CONTAINS]->(t:Table)\nMATCH (t)-[:CONTAINS]->(c:Column)\n"
        "RETURN s.name AS schema, t.name AS table, c.name AS column, c.id AS id,\n"
        "  c.source_column AS source_column, c.data_type AS data_type,\n"
        "  c.description AS description",
        db=DATABASE,
    ):
        found[(row["schema"], row["table"], row["column"])] = row
    return found


def _foreign_keys() -> set[tuple[str, str]]:
    return {
        (row["source"], row["target"])
        for row in cypher.read(
            "MATCH (a:Column)-[:FOREIGN_KEY]->(b:Column) "
            "RETURN a.id AS source, b.id AS target"
        )
    }


@pytest.fixture
def ingested() -> dict[tuple[str, ...], dict[str, Any]]:
    for outcome in (_sales(ORDERS, CUSTOMERS), CRM, PICKED):
        ingest_schema(DATABASE, outcome)
    return _catalog()


def test_a_feature_group_is_a_table_and_a_feature_a_column(
    ingested: dict[tuple[str, ...], dict[str, Any]],
) -> None:
    orders = ingested[("sales_mysql", "sales_orders")]
    assert (orders["feature_group"], orders["version"], orders["table_type"]) == (
        "sales_orders",
        1,
        "external",
    )
    assert orders["group_id"] == ORDERS.id
    assert orders["pk"] == ["order_id"]
    assert orders["description"] == "Orders"
    column = ingested[("sales_mysql", "sales_orders", "customer_id")]
    assert (column["source_column"], column["data_type"]) == ("CUSTOMER_ID", "bigint")
    picked = ingested[("feature_groups", "web_events")]
    assert (picked["table_type"], picked["version"]) == ("cached", 2)
    assert len(_foreign_keys()) == 2
    sources = {
        row["name"]: row["source"]
        for row in cypher.read(
            "MATCH (s:Schema) RETURN s.name AS name, s.source AS source"
        )
    }
    assert set(sources) == {"sales_mysql", "crm_pg", "feature_groups"}
    assert '"crm_pg"' in sources["crm_pg"]


def test_the_sources_are_the_schemas_with_the_entry_that_selected_each(
    ingested: dict[tuple[str, ...], dict[str, Any]],
) -> None:
    """What ``GET /api/sources`` returns: a schema a source database filled
    and holds no ``ontology.yaml`` entry is no source."""
    from auto_ontology.dal.datasources import list_sources

    ontology = Ontology()
    ontology.schema(ontology.database(DATABASE), "unpicked")

    assert list_sources() == [
        {
            "database_name": DATABASE,
            "schema": "crm_pg",
            "tables": 2,
            "source": CRM.record,
        },
        {
            "database_name": DATABASE,
            "schema": "feature_groups",
            "tables": 1,
            "source": PICKED.record,
        },
        {
            "database_name": DATABASE,
            "schema": "sales_mysql",
            "tables": 2,
            "source": _sales(ORDERS, CUSTOMERS).record,
        },
    ]


def test_one_source_ingested_alone_leaves_the_others_as_they_were(
    ingested: dict[tuple[str, ...], dict[str, Any]],
) -> None:
    ontology = Ontology()
    crm_term = ontology.term("Lead", represents=[ingested[("crm_pg", "leads")]["id"]])
    tag = ontology.tag("PII")
    ontology.label(tag, "column", ingested[("crm_pg", "leads", "account_id")]["id"])
    keys_before = _foreign_keys()

    # The sales source lost a table and its orders gained a column.
    grown = replace(
        ORDERS,
        features=(
            *ORDERS.features,
            Feature("total", "decimal(18,4)", column_name="TOTAL"),
        ),
    )
    ingest_schema(DATABASE, _sales(grown))

    after = _catalog()
    for key, row in ingested.items():
        if key[0] == "crm_pg" or key[0] == "feature_groups":
            assert after[key] == row, key
    assert ("sales_mysql", "sales_customers") not in after
    assert (
        after[("sales_mysql", "sales_orders")]["id"]
        == ingested[("sales_mysql", "sales_orders")]["id"]
    )
    assert ("sales_mysql", "sales_orders", "total") in after
    crm_keys = {
        (s, t)
        for s, t in keys_before
        if s == ingested[("crm_pg", "leads", "account_id")]["id"]
    }
    # The sales source's foreign key went with its table; the crm one stayed.
    assert _foreign_keys() == crm_keys
    assert cypher.read("MATCH (m:Term {id: $id}) RETURN m.id AS id", id=crm_term)
    assert cypher.read(
        "MATCH (c:Column {id: $id})-[:TAGGED]->(:Tag) RETURN c.id AS id",
        id=ingested[("crm_pg", "leads", "account_id")]["id"],
    )


def test_a_feature_group_a_source_gains_is_a_table_and_its_features_columns() -> None:
    """The second ingest adds the group through the diff, not the first
    ingest's bulk write, and the generator reads only what carries a group."""
    from auto_ontology.dal.metrics import fetch_semantic_tables

    ingest_schema(DATABASE, _sales(ORDERS))
    ingest_schema(DATABASE, _sales(ORDERS, CUSTOMERS))

    after = _catalog()
    customers = after[("sales_mysql", "sales_customers")]
    assert (
        customers["feature_group"],
        customers["version"],
        customers["group_id"],
        customers["pk"],
    ) == ("sales_customers", 1, CUSTOMERS.id, ["customer_id"])
    assert after[("sales_mysql", "sales_customers", "name")]["source_column"] == "NAME"
    semantic = {row["name"]: row for row in fetch_semantic_tables(DATABASE)}
    assert semantic["sales_customers"]["feature_store"] == STORE
    assert {
        column["name"]: column["source_column"]
        for column in semantic["sales_customers"]["columns"]
    } == {"customer_id": "CUSTOMER_ID", "name": "NAME"}


def test_a_source_ontology_yaml_no_longer_names_is_removed_with_its_terms(
    ingested: dict[tuple[str, ...], dict[str, Any]],
) -> None:
    ontology = Ontology()
    picked_term = ontology.term(
        "Web event", represents=[ingested[("feature_groups", "web_events")]["id"]]
    )
    crm_term = ontology.term("Lead", represents=[ingested[("crm_pg", "leads")]["id"]])

    # The crm listing failed this run: it is neither ingested nor removed.
    assert remove_unselected(DATABASE, ["sales_mysql", "crm_pg"]) == ["feature_groups"]

    after = _catalog()
    assert not [key for key in after if key[0] == "feature_groups"]
    assert {k: v for k, v in after.items() if k[0] != "feature_groups"} == {
        k: v for k, v in ingested.items() if k[0] != "feature_groups"
    }
    assert not cypher.read("MATCH (m:Term {id: $id}) RETURN m.id AS id", id=picked_term)
    assert cypher.read("MATCH (m:Term {id: $id}) RETURN m.id AS id", id=crm_term)


def test_a_feature_groups_description_replaces_the_graphs_unless_certified(
    ingested: dict[tuple[str, ...], dict[str, Any]],
) -> None:
    orders_id = ingested[("sales_mysql", "sales_orders")]["id"]
    customers_id = ingested[("sales_mysql", "sales_customers")]["id"]
    cypher.write(
        "MATCH (t:Table {id: $id}) SET t.description = 'Curated', "
        "t.description_certified = true",
        id=customers_id,
    )
    cypher.write(
        "MATCH (t:Table {id: $id}) SET t.description = 'Generated'", id=orders_id
    )
    described = replace(CUSTOMERS, description="From Hopsworks")
    ingest_schema(DATABASE, _sales(replace(ORDERS, description="Sold"), described))
    after = _catalog()
    assert after[("sales_mysql", "sales_orders")]["description"] == "Sold"
    assert after[("sales_mysql", "sales_customers")]["description"] == "Curated"

    # A feature group without a description leaves the graph's.
    ingest_schema(DATABASE, _sales(replace(ORDERS, description=None), described))
    assert _catalog()[("sales_mysql", "sales_orders")]["description"] == "Sold"


def test_a_source_that_selects_nothing_is_emptied(
    ingested: dict[tuple[str, ...], dict[str, Any]],
) -> None:
    ingest_schema(DATABASE, _sales())
    after = _catalog()
    assert not [key for key in after if key[0] == "sales_mysql"]
    assert [key for key in after if key[0] == "crm_pg"]


def test_a_semantic_foreign_key_may_cross_two_data_sources(
    ingested: dict[tuple[str, ...], dict[str, Any]],
) -> None:
    """Both are schemas of the feature store's one database (plan D39)."""
    from auto_ontology.dal.attributes import merge_column_attribute, merge_semantic_fk
    from auto_ontology.dal.terms import upsert_table_term

    accounts = ingested[("crm_pg", "accounts")]["id"]
    upsert_table_term("Account", "An account", accounts)
    attribute = merge_column_attribute(
        term_name="Account",
        table_id=accounts,
        source_column="account_id",
        attr_name="Account id",
        datatype="bigint",
    )
    assert attribute is not None
    assert merge_semantic_fk(
        ingested[("sales_mysql", "sales_orders", "customer_id")]["id"], attribute
    )
