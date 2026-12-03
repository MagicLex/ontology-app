# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The sources stage (plan D36) against the shared fakes: no cluster, no Trino."""

from __future__ import annotations

import re
from typing import Any

import pandas as pd
import pytest

from auto_ontology.hopsworks.config import (
    DataSourceEntry,
    FeatureGroupRef,
    FeatureGroupsEntry,
)
from auto_ontology.hopsworks.feature_groups import EXTERNAL, Feature, TableListing
from auto_ontology.hopsworks.sources_stage import SourcesStage, SourceStopped
from auto_ontology.hopsworks.tests.fakes import (
    PROJECT,
    STORE_ID,
    FakeFeatureStore,
    FakeRecord,
    FakeTrino,
    cached_group,
    declared_keys,
    described,
    unique_probe,
)

CATALOG = f"{PROJECT}__sales_mysql"


def _store(**overrides: Any) -> FakeFeatureStore:
    store = FakeFeatureStore(
        data_sources={
            "sales_mysql": {
                "ontmount": [
                    TableListing("ontmount", None, "sales_orders"),
                    TableListing("ontmount", None, "sales_customers"),
                ]
            }
        },
        catalog_list=[
            {
                "name": CATALOG,
                "connectorType": "mysql",
                "createdFromDataSource": "sales_mysql",
                "createdFromFeaturestoreId": STORE_ID,
                "scope": "PROJECT",
                "status": "SYNCED",
            }
        ],
    )
    for name, value in overrides.items():
        setattr(store, name, value)
    return store


def _trino() -> FakeTrino:
    return (
        FakeTrino()
        .on(r"^SHOW SCHEMAS", pd.DataFrame({"Schema": ["ontmount"]}))
        .on(
            r'DESCRIBE .*"sales_orders"',
            described(
                ("order_id", "bigint"),
                ("customer_id", "bigint"),
                ("order_date", "date", "When it was ordered"),
                ("c_year", "date"),
                ("Bad Name", "varchar(10)"),
            ),
        )
        .on(
            r'DESCRIBE .*"sales_customers"',
            described(("customer_id", "bigint"), ("name", "varchar(100)")),
        )
        .on(
            r"system\.query",
            declared_keys(
                ("ontmount", "sales_orders", "order_id", "p", 1, None, None, None),
                (
                    "ontmount",
                    "SALES_CUSTOMERS",
                    "Customer_ID",
                    "p",
                    1,
                    None,
                    None,
                    None,
                ),
                (
                    "ontmount",
                    "sales_orders",
                    "customer_id",
                    "f",
                    1,
                    "ontmount",
                    "sales_customers",
                    "customer_id",
                ),
            ),
        )
        .on(r"SELECT \(SELECT count", unique_probe(10, 10))
        .on(r" LIMIT 1$", pd.DataFrame())
    )


def _stage(store: FakeFeatureStore, trino: FakeTrino, **kwargs: Any) -> SourcesStage:
    clock = iter(range(0, 10_000, 10))
    return SourcesStage(
        store=store,
        trino=trino,
        record=kwargs.pop("record", FakeRecord()),
        sleep=lambda _: None,
        clock=lambda: float(next(clock)),
        **kwargs,
    )


def test_a_source_is_mounted_with_trinos_types_and_its_verified_declared_keys() -> None:
    store, trino, record = _store(), _trino(), FakeRecord()
    outcomes, failed = _stage(store, trino, record=record).run(
        [DataSourceEntry("sales_mysql", ("sales_orders", "sales_customers"))]
    )

    assert failed == []
    (outcome,) = outcomes
    assert outcome.schema == "sales_mysql"
    assert outcome.record == {
        "data_source": "sales_mysql",
        "tables": ["sales_orders", "sales_customers"],
        "database": None,
    }
    orders = store.groups[("sales_orders", 1)]
    assert [(f.name, f.type, f.column_name, f.primary) for f in orders.features] == [
        ("order_id", "bigint", "order_id", True),
        ("customer_id", "bigint", "customer_id", False),
        ("order_date", "date", "order_date", False),
        ("c_year", "date", "c_year", False),
        ("bad_name", "varchar(10)", "Bad Name", False),
    ]
    assert orders.features[2].description == "When it was ordered"
    assert (orders.database, orders.group, orders.table) == (
        "ontmount",
        None,
        "sales_orders",
    )
    # The model is off: no event time is guessed.
    assert orders.event_time is None
    # The declared key arrives in the source's spelling and is matched by case.
    assert store.groups[("sales_customers", 1)].primary_key == ("customer_id",)
    assert [fk.__dict__ for fk in outcome.foreign_keys] == [
        {
            "table": "sales_orders",
            "columns": ("customer_id",),
            "referenced_table": "sales_customers",
            "referenced_columns": ("customer_id",),
        }
    ]
    assert record.catalogs == {
        CATALOG: {"data_source": "sales_mysql", "created": False}
    }
    assert {key: m["created"] for key, m in record.mounts.items()} == {
        ("sales_orders", 1): True,
        ("sales_customers", 1): True,
    }
    # One fixed statement per source type, through the catalog, never `*`.
    (keys,) = [s for s in trino.executed if "system.query" in s]
    assert keys.startswith("SELECT table_schema, table_name, column_name")
    assert "information_schema.key_column_usage" in keys and "''ontmount''" in keys
    assert not any(s.lstrip().upper().startswith("SELECT *") for s in trino.executed)


def test_a_refused_pass_through_falls_back_to_a_key_named_like_one() -> None:
    trino = _trino().on(
        r"system\.query",
        RuntimeError("PERMISSION_DENIED: Cannot execute function system.query"),
    )
    store = _store()
    outcomes, failed = _stage(store, trino).run(
        [DataSourceEntry("sales_mysql", ("sales_orders",))]
    )
    assert failed == []
    assert store.groups[("sales_orders", 1)].primary_key == ("order_id",)
    assert outcomes[0].foreign_keys == []


def test_a_candidate_the_probe_shows_duplicated_is_no_key() -> None:
    trino = _trino().on(r"SELECT \(SELECT count", unique_probe(377, 150))
    store = _store()
    _stage(store, trino).run([DataSourceEntry("sales_mysql", ("sales_orders",))])
    assert store.groups[("sales_orders", 1)].primary_key == ()


def test_the_model_proposes_the_key_and_an_event_time() -> None:
    def inferred(columns: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "features": [
                {"originalName": c["name"], "newName": f"n_{c['name']}"}
                for c in columns
            ],
            "suggestedPrimaryKey": ["n_order_id"],
            "suggestedEventTime": "n_order_date",
        }

    trino = _trino().on(r"system\.query", RuntimeError("PERMISSION_DENIED"))
    store = _store(inferred=inferred)
    _stage(store, trino).run([DataSourceEntry("sales_mysql", ("sales_orders",))])
    orders = store.groups[("sales_orders", 1)]
    assert orders.primary_key == ("order_id",)
    assert orders.event_time == "order_date"
    # Without describe_tables the model is sent names and types, no rows.
    assert all(column["values"] == [] for column in store.inference_requests[0])

    def personal(columns: list[dict[str, Any]]) -> dict[str, Any]:
        return {**inferred(columns), "suggestedEventTime": "n_birth_date"}

    # A date the PII rules flag is taken like any other.
    trino = (
        _trino()
        .on(r"system\.query", RuntimeError("PERMISSION_DENIED"))
        .on(
            r'DESCRIBE .*"sales_orders"',
            described(("order_id", "bigint"), ("birth_date", "date")),
        )
    )
    store = _store(inferred=personal)
    _stage(store, trino).run([DataSourceEntry("sales_mysql", ("sales_orders",))])
    assert store.groups[("sales_orders", 1)].event_time == "birth_date"


def test_a_mount_the_system_created_gains_new_columns_and_stops_on_a_changed_type() -> (
    None
):
    store = _store()
    record = FakeRecord()
    stage = _stage(store, _trino(), record=record)
    stage.run([DataSourceEntry("sales_mysql", ("sales_customers",))])

    grown = _trino().on(
        r'DESCRIBE .*"sales_customers"',
        described(
            ("customer_id", "bigint"), ("name", "varchar(100)"), ("tier", "varchar(5)")
        ),
    )
    outcomes, failed = _stage(store, grown, record=record).run(
        [DataSourceEntry("sales_mysql", ("sales_customers",))]
    )
    assert failed == []
    assert [f.name for f in outcomes[0].groups[0].features][-1] == "tier"
    assert ("append_features", "sales_customers", ["tier"]) in store.calls

    changed = _trino().on(
        r'DESCRIBE .*"sales_customers"',
        described(("customer_id", "varchar(20)"), ("name", "varchar(100)")),
    )
    outcomes, failed = _stage(store, changed, record=record).run(
        [DataSourceEntry("sales_mysql", ("sales_customers",))]
    )
    assert (outcomes, failed) == ([], ["sales_mysql"])


def test_a_mount_the_system_found_is_read_as_it_is() -> None:
    store = _store()
    store.add(cached_group("legacy_customers", columns=(("customer_id", "bigint"),)))
    found = store.groups.pop(("legacy_customers", 1))
    store.add(
        found.__class__(
            **{
                **found.__dict__,
                "kind": EXTERNAL,
                "data_source": "sales_mysql",
                "database": "ontmount",
                "table": "sales_customers",
            }
        )
    )
    trino = _trino().on(
        r'DESCRIBE .*"sales_customers"',
        described(("customer_id", "varchar(20)"), ("tier", "varchar(5)")),
    )
    record = FakeRecord()
    outcomes, failed = _stage(store, trino, record=record).run(
        [DataSourceEntry("sales_mysql", ("sales_customers",))]
    )
    assert failed == []
    assert outcomes[0].groups[0].name == "legacy_customers"
    assert not [call for call in store.calls if call[0] != "create_catalog"]
    assert record.mounts[("legacy_customers", 1)]["created"] is False


def _mount_of_customers(name: str, group_id: int, columns: Any) -> Any:
    found = cached_group(name, columns=columns, key=("customer_id",), group_id=group_id)
    return found.__class__(
        **{
            **found.__dict__,
            "kind": EXTERNAL,
            "data_source": "sales_mysql",
            "database": "ontmount",
            "table": "sales_customers",
        }
    )


@pytest.mark.parametrize(
    ("recorded", "read"),
    [((), "sales_customers"), (("customers_copy",), "customers_copy")],
)
def test_of_several_mounts_of_a_table_the_recorded_then_the_one_named_after_it_is_read(
    recorded: tuple[str, ...], read: str
) -> None:
    store = _store()
    full = (("customer_id", "bigint"), ("name", "varchar(100)"))
    store.add(_mount_of_customers("customers_part", 1, full[:1]))
    store.add(_mount_of_customers("sales_customers", 3, full))
    store.add(_mount_of_customers("customers_copy", 2, full))
    record = FakeRecord()
    for name in recorded:
        record.mount(name, 1, 2, "sales_mysql", "ontmount.sales_customers", False)
    outcomes, failed = _stage(store, _trino(), record=record).run(
        [DataSourceEntry("sales_mysql", ("sales_customers",))]
    )
    assert failed == []
    assert [group.name for group in outcomes[0].groups] == [read]


def test_the_systems_own_tables_are_never_a_sources_tables() -> None:
    store = _store()
    store.data_sources["sales_mysql"]["ontmount"] += [
        TableListing("ontmount", None, "app_sales_p3__messages"),
        TableListing("ontmount", None, "sales_r9_customer_ab12_entity_alias_1"),
    ]
    stage = _stage(
        store,
        _trino(),
        own_tables=re.compile(
            r"^(?:[a-z0-9_]*_entity_(?:alias|vectors)_1$|app_sales_p3__)"
        ),
    )
    assert [t.table for t in stage.tables(DataSourceEntry("sales_mysql", None))] == [
        "sales_orders",
        "sales_customers",
    ]
    with pytest.raises(SourceStopped, match="fits 0 tables"):
        stage.tables(DataSourceEntry("sales_mysql", ("app_sales_p3__messages",)))


def test_a_new_catalog_is_waited_for_until_a_statement_on_it_answers() -> None:
    store = _store(catalog_list=[])
    answers = iter([False, False, True])

    def schemas(_: str) -> pd.DataFrame:
        if not next(answers):
            raise RuntimeError("CATALOG_NOT_FOUND")
        return pd.DataFrame({"Schema": ["ontmount"]})

    trino = _trino().on(r"^SHOW SCHEMAS", schemas)
    record = FakeRecord()
    outcomes, failed = _stage(store, trino, record=record).run(
        [DataSourceEntry("sales_mysql", ("sales_orders",))]
    )
    assert failed == []
    assert ("create_catalog", "sales_mysql") in store.calls
    assert record.catalogs[CATALOG]["created"] is True


@pytest.mark.parametrize(
    ("capability", "message"),
    [
        (
            {"dynamicCatalogs": False, "nextScheduledRestart": "2026-12-02T02:00:00Z"},
            "next restart, at 2026-12-02T02:00:00Z",
        ),
        ({"dynamicCatalogs": True, "nextScheduledRestart": None}, "approval"),
        (
            {"dynamicCatalogs": True, "nextScheduledRestart": "2026-12-01T10:01:00Z"},
            "did not answer within 5 minutes",
        ),
    ],
)
def test_a_catalog_that_does_not_answer_stops_the_source(
    capability: dict[str, Any], message: str, caplog: pytest.LogCaptureFixture
) -> None:
    store = _store(catalog_list=[], capability=capability)
    trino = _trino().on(r"^SHOW SCHEMAS", RuntimeError("CATALOG_NOT_FOUND"))
    stage = _stage(store, trino)
    with pytest.raises(SourceStopped, match=message):
        stage.catalog("sales_mysql")


def test_a_member_who_may_not_create_the_catalog_is_told_a_data_owner_must() -> None:
    store = _store(catalog_list=[], refuse_catalogs=True)
    with pytest.raises(
        SourceStopped, match="a Data owner of the project has to create it"
    ):
        _stage(store, _trino()).catalog("sales_mysql")


def test_tables_are_found_in_the_databases_the_data_source_lists() -> None:
    store = _store()
    store.data_sources["sales_mysql"]["archive"] = [
        TableListing("archive", None, "sales_orders"),
        TableListing("archive", None, "old_orders"),
    ]
    stage = _stage(store, _trino())
    assert stage.tables(DataSourceEntry("sales_mysql", ("old_orders",))) == [
        TableListing("archive", None, "old_orders")
    ]
    assert stage.tables(DataSourceEntry("sales_mysql", ("archive.sales_orders",))) == [
        TableListing("archive", None, "sales_orders")
    ]
    with pytest.raises(SourceStopped, match=r"fits 2 tables.*<schema>\.<table>"):
        stage.tables(DataSourceEntry("sales_mysql", ("sales_orders",)))
    with pytest.raises(SourceStopped, match="give the source a database"):
        stage.tables(DataSourceEntry("sales_mysql", None))
    assert len(stage.tables(DataSourceEntry("sales_mysql", None, "archive"))) == 2


def test_picked_feature_groups_are_read_and_a_missing_one_left_out() -> None:
    store = _store()
    store.add(cached_group("web_events", 2))
    outcomes, failed = _stage(store, _trino()).run(
        [
            FeatureGroupsEntry(
                (FeatureGroupRef("web_events", 2), FeatureGroupRef("gone", 1))
            )
        ]
    )
    assert failed == []
    assert [g.name for g in outcomes[0].groups] == ["web_events"]
    assert outcomes[0].record == {
        "feature_groups": [
            {"name": "web_events", "version": 2},
            {"name": "gone", "version": 1},
        ]
    }


def test_only_one_source_runs_with_only() -> None:
    store = _store()
    store.add(cached_group("web_events", 2))
    entries = [
        DataSourceEntry("sales_mysql", ("sales_orders",)),
        FeatureGroupsEntry((FeatureGroupRef("web_events", 2),)),
    ]
    outcomes, _ = _stage(store, _trino()).run(entries, only="feature_groups")
    assert [o.schema for o in outcomes] == ["feature_groups"]
    with pytest.raises(ValueError, match="no source"):
        _stage(store, _trino()).run(entries, only="crm")


def test_described_features_carry_the_models_descriptions_with_describe_tables() -> (
    None
):
    def inferred(columns: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "features": [
                {
                    "originalName": c["name"],
                    "newName": c["name"],
                    "description": f"About {c['name']}",
                }
                for c in columns
            ],
            "suggestedPrimaryKey": ["customer_id"],
            "suggestedDescription": "Customers",
        }

    trino = _trino().on(
        r'^SELECT "customer_id", "name" FROM',
        pd.DataFrame({"customer_id": [1, 2], "name": ["A", None]}),
    )
    store = _store(inferred=inferred)
    _stage(store, trino, describe=True).run(
        [DataSourceEntry("sales_mysql", ("sales_customers",))]
    )
    customers = store.groups[("sales_customers", 1)]
    assert customers.description == "Customers"
    assert [f.description for f in customers.features] == [
        "About customer_id",
        "About name",
    ]
    assert store.inference_requests[0][1]["values"] == ["A", ""]


def test_the_feature_type_of_a_created_mount_is_recorded_as_trino_names_it() -> None:
    store = _store()
    trino = _trino().on(
        r'DESCRIBE .*"sales_customers"',
        described(
            ("customer_id", "bigint"),
            ("joined", "timestamp(0) with time zone"),
            ("doc", "json"),
        ),
    )
    _stage(store, trino).run([DataSourceEntry("sales_mysql", ("sales_customers",))])
    assert [f.type for f in store.groups[("sales_customers", 1)].features] == [
        "bigint",
        "timestamp(0) with time zone",
        "json",
    ]
    assert isinstance(store.groups[("sales_customers", 1)].features[0], Feature)


def test_a_catalog_trino_refused_stops_the_source_with_its_reason() -> None:
    store = _store()
    store.catalog_list[0].update(status="FAILED", failureReason="Access denied")
    with pytest.raises(SourceStopped, match="refused catalog .*: Access denied"):
        _stage(store, _trino()).catalog("sales_mysql")


def test_a_table_whose_row_does_not_read_is_not_mounted() -> None:
    trino = _trino().on(
        r'"sales_orders" LIMIT 1$', RuntimeError("PERMISSION_DENIED: Cannot select")
    )
    store = _store()
    outcomes, failed = _stage(store, trino).run(
        [DataSourceEntry("sales_mysql", ("sales_orders",))]
    )
    assert (outcomes, failed) == ([], ["sales_mysql"])
    assert ("sales_orders", 1) not in store.groups
