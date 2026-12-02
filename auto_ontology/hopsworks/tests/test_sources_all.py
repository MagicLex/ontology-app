# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""``tables: all`` over the project's online database, ``exclude`` and
``feature_groups: all`` in the sources stage, against the shared fakes."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

import pandas as pd

from auto_ontology.hopsworks.config import (
    DataSourceEntry,
    FeatureGroupRef,
    FeatureGroupsEntry,
)
from auto_ontology.hopsworks.feature_groups import (
    EXTERNAL,
    STREAM,
    AppTables,
    FeatureGroupInfo,
    TableListing,
)
from auto_ontology.hopsworks.sources_stage import SourceOutcome
from auto_ontology.hopsworks.tests.fakes import (
    PROJECT,
    FakeFeatureStore,
    FakeTrino,
    cached_group,
    described,
    unique_probe,
)
from auto_ontology.hopsworks.tests.test_sources_stage import _stage, _store

#: Tables of an online database that are no source tables.
NOT_DATA = (
    "app_sales_ontology_r9__chats",
    "app_old_app__notes",
    "agent_a2a_tasks",
    "agent_memory_messages_1",
    "agent_memory_schema_1",
    "otel_spans_1",
    "online_ingestion_result",
    "sales_r9_customer_entity_alias_1",
)


def _online(name: str, version: int = 1, **more: Any) -> FeatureGroupInfo:
    return replace(cached_group(name, version), online=True, **more)


def _external(name: str, table: str, group_id: int, **more: Any) -> FeatureGroupInfo:
    return replace(
        cached_group(name, group_id=group_id),
        kind=EXTERNAL,
        data_source="sales_mysql",
        database=PROJECT,
        table=table,
        **more,
    )


def _listed(store: FakeFeatureStore, *tables: str) -> None:
    store.data_sources["sales_mysql"][PROJECT] += [
        TableListing(PROJECT, None, table) for table in tables
    ]


def _trino() -> FakeTrino:
    return (
        FakeTrino()
        .on(r"^SHOW SCHEMAS", pd.DataFrame({"Schema": [PROJECT]}))
        .on(r"^DESCRIBE ", described(("id", "bigint"), ("name", "varchar(100)")))
        .on(r"system\.query", RuntimeError("PERMISSION_DENIED"))
        .on(r"SELECT \(SELECT count", unique_probe(10, 10))
        .on(r" LIMIT 1$", pd.DataFrame())
    )


def _the_online_database() -> FakeFeatureStore:
    """An online database: two wwi tables, an online feature
    group's table, what holds no data, and feature groups: one online, one
    offline only, one stream, an agent's memory."""
    store = _store(
        apps=AppTables(frozenset({"app_sales_ontology_r9__chats"}), ("app_old_app__",))
    )
    _listed(store, "customers_1", "staging_orders", *NOT_DATA)
    store.add(_online("customers"))
    store.add(cached_group("orders_history"))
    store.add(replace(cached_group("clicks"), kind=STREAM))
    store.add(_online("agent_memory_messages"))
    return store


#: ``ONTOLOGY_OWN_TABLES``: the online tables of every system's entity
#: feature groups.
OWN = re.compile(r"^[a-z0-9_]*_entity_(?:alias|vectors)_1$")


def _by_schema(outcomes: list[SourceOutcome]) -> dict[str, list[str]]:
    return {o.schema: sorted(g.name for g in o.groups) for o in outcomes}


def test_all_over_the_online_database_takes_its_data_and_every_feature_group() -> None:
    store = _the_online_database()
    stage = _stage(store, _trino(), own_tables=OWN)

    outcomes, failed = stage.run(
        [DataSourceEntry("sales_mysql", None, exclude=("staging_*",))]
    )

    assert failed == []
    assert _by_schema(outcomes) == {
        "sales_mysql": ["sales_customers", "sales_orders"],
        "feature_groups": ["clicks", "customers", "orders_history"],
    }
    # Read through its offline table, never mounted over its online one.
    assert [c for c in store.calls if c[0] == "create_external"] == [
        ("create_external", "sales_orders", "sales_mysql", "sales_orders"),
        ("create_external", "sales_customers", "sales_mysql", "sales_customers"),
    ]
    assert outcomes[1].record == {
        "feature_groups": "all",
        "exclude": ["staging_*"],
        "implied_by": "sales_mysql",
    }
    assert outcomes[0].record["exclude"] == ["staging_*"]


def test_without_the_apps_registry_an_apps_tables_go_by_their_prefix() -> None:
    store = _the_online_database()
    store.apps = None
    stage = _stage(store, _trino())

    listed = [t.table for t in stage.tables(DataSourceEntry("sales_mysql", None))]

    assert [t for t in listed if t.startswith("app_")] == []
    assert "sales_r9_customer_entity_alias_1" in listed


def test_an_explicit_feature_groups_entry_decides_which_feature_groups_come() -> None:
    store = _the_online_database()

    outcomes, failed = _stage(store, _trino(), own_tables=OWN).run(
        [
            DataSourceEntry("sales_mysql", None),
            FeatureGroupsEntry((FeatureGroupRef("orders_history", 1),)),
        ]
    )

    assert failed == []
    assert _by_schema(outcomes) == {
        "sales_mysql": ["sales_customers", "sales_orders", "staging_orders"],
        "feature_groups": ["orders_history"],
    }


def test_a_named_online_table_is_read_as_its_feature_group_once() -> None:
    store = _the_online_database()

    outcomes, failed = _stage(store, _trino()).run(
        [
            DataSourceEntry("sales_mysql", ("customers_1", "sales_orders")),
            FeatureGroupsEntry(None),
        ]
    )

    assert failed == []
    assert _by_schema(outcomes) == {
        "sales_mysql": ["customers", "sales_orders"],
        "feature_groups": ["clicks", "orders_history"],
    }
    assert ("create_external", "customers_1", "sales_mysql", "customers_1") not in (
        store.calls
    )


def test_all_over_another_database_implies_no_feature_groups() -> None:
    store = _store(online_database="another_project")
    store.add(cached_group("orders_history"))

    outcomes, _ = _stage(store, _trino()).run([DataSourceEntry("sales_mysql", None)])

    assert [o.schema for o in outcomes] == ["sales_mysql"]


def test_feature_groups_all_reads_external_ones_through_their_data_sources() -> None:
    """Of two mounts of one table a data_source entry reads one; under
    feature_groups: all the other is a feature group of its own, and exclude
    takes one out by its name."""
    store = _store(catalog_list=[])
    store.data_sources["crm_pg"] = {"crm": [TableListing("crm", "public", "accounts")]}
    store.connector_types["crm_pg"] = "postgresql"
    store.add(_external("sales_customers", "sales_customers", 11))
    store.add(_external("cities_renamed", "sales_customers", 12))
    store.add(
        replace(
            _external("accounts", "accounts", 13),
            data_source="crm_pg",
            database="crm",
            group="public",
        )
    )
    store.add(replace(_external("accounts_copy", "accounts", 14), data_source="crm_pg"))
    store.add(replace(_external("by_query", "", 15), table=None, query="SELECT 1"))
    store.add(cached_group("orders_history"))
    stage = _stage(store, _trino())

    outcomes, failed = stage.run(
        [
            DataSourceEntry("sales_mysql", ("sales_customers",)),
            FeatureGroupsEntry(None, exclude=("accounts_copy",)),
        ]
    )

    assert failed == []
    assert _by_schema(outcomes) == {
        "sales_mysql": ["sales_customers"],
        "feature_groups": ["accounts", "cities_renamed", "orders_history"],
    }
    assert ("create_catalog", "crm_pg") in store.calls
    assert not [c for c in store.calls if c[0] == "create_external"]
    # Run alone, it still leaves the data_source entry's mount to it.
    alone, _ = _stage(store, _trino()).run(
        [
            DataSourceEntry("sales_mysql", ("sales_customers",)),
            FeatureGroupsEntry(None, exclude=("accounts_copy",)),
        ],
        only="feature_groups",
    )
    assert _by_schema(alone) == {
        "feature_groups": ["accounts", "cities_renamed", "orders_history"]
    }
