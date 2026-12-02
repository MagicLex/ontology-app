# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Bindings and the Trino reader (plan D37), with no Trino server."""

from __future__ import annotations

from typing import Any

import pytest

from auto_ontology.hopsworks.bindings import (
    Catalog,
    Unreadable,
    bind,
    catalog_of,
    relation,
)
from auto_ontology.hopsworks.feature_groups import (
    EXTERNAL,
    STREAM,
    Feature,
    FeatureGroupInfo,
)
from auto_ontology.hopsworks.tests.fakes import STORE, STORE_ID, cached_group
from auto_ontology.hopsworks.trino_reader import TrinoReader, bindings_of

MYSQL = Catalog("ontmount__sales_mysql", "mysql", "sales_mysql")
POSTGRES = Catalog("ontmount__crm_pg", "postgresql", "crm_pg")


def _mounted(
    data_source: str, database: str | None, group: str | None
) -> FeatureGroupInfo:
    return FeatureGroupInfo(
        id=7,
        name="orders",
        version=1,
        feature_store=STORE,
        kind=EXTERNAL,
        features=(
            Feature("order_id", "bigint", column_name="OrderID"),
            Feature("total", "decimal(18,4)"),
        ),
        data_source=data_source,
        database=database,
        group=group,
        table="Orders",
    )


def test_a_mounted_table_is_named_through_its_data_sources_catalog() -> None:
    assert (
        relation(_mounted("sales_mysql", "ontmount", None), [MYSQL, POSTGRES])
        == '"ontmount__sales_mysql"."ontmount"."Orders"'
    )
    # A single-database connector takes the group, the schema.
    assert (
        relation(_mounted("crm_pg", "crm", "public"), [POSTGRES])
        == '"ontmount__crm_pg"."public"."Orders"'
    )
    with pytest.raises(Unreadable, match="needs the table's schema"):
        relation(_mounted("crm_pg", "crm", None), [POSTGRES])
    with pytest.raises(Unreadable, match="no Trino catalog"):
        relation(_mounted("sales_mysql", "ontmount", None), [POSTGRES])


@pytest.mark.parametrize(
    ("time_travel_format", "kind", "catalog"),
    [
        ("DELTA", "cached", "delta"),
        ("HUDI", STREAM, "hudi"),
        ("NONE", "cached", "hive"),
    ],
)
def test_a_cached_or_stream_group_is_named_by_its_format(
    time_travel_format: str, kind: str, catalog: str
) -> None:
    group = cached_group("web_events", 2, time_travel_format=time_travel_format)
    group = FeatureGroupInfo(**{**group.__dict__, "kind": kind})
    assert relation(group, []) == f'"{catalog}"."{STORE}"."web_events_2"'


def test_a_binding_reads_named_columns_under_their_feature_names() -> None:
    binding = bind("sales_mysql", _mounted("sales_mysql", "ontmount", None), [MYSQL])
    assert binding.columns == {"order_id": "OrderID", "total": "total"}
    assert binding.select() == (
        '(SELECT "OrderID" AS "order_id", "total" AS "total" '
        'FROM "ontmount__sales_mysql"."ontmount"."Orders")'
    )
    assert binding.select(["total"]) == (
        '(SELECT "total" AS "total" FROM "ontmount__sales_mysql"."ontmount"."Orders")'
    )


def test_the_catalog_of_a_data_source_is_the_projects_and_not_a_removed_one() -> None:
    listed = [
        {"name": "a", "createdFromDataSource": "sales_mysql", "scope": "PRIVATE"},
        {
            "name": "b",
            "createdFromDataSource": "sales_mysql",
            "operation": "REMOVE",
        },
        {
            "name": "c",
            "createdFromDataSource": "sales_mysql",
            "createdFromFeaturestoreId": 1,
        },
        {
            "name": "d",
            "createdFromDataSource": "sales_mysql",
            "createdFromFeaturestoreId": STORE_ID,
            "connectorType": "mysql",
        },
    ]
    assert catalog_of(listed, "sales_mysql", STORE_ID) == Catalog(
        "d", "mysql", "sales_mysql"
    )
    assert catalog_of(listed, "crm_pg", STORE_ID) is None


class _Cursor:
    def __init__(self, answers: list[Any], log: list[str]) -> None:
        self._answers, self._log = answers, log
        self.description = [("a",), ("b",)]
        self._rows: list[tuple[Any, ...]] = []

    def execute(self, sql: str) -> None:
        self._log.append(sql)
        answer = self._answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        self._rows = answer

    def fetchmany(self, size: int) -> list[tuple[Any, ...]]:
        return self._rows[:size]

    def cancel(self) -> None:
        self._log.append("cancel")

    def close(self) -> None:
        pass


class _Connection:
    def __init__(self, answers: list[Any], log: list[str]) -> None:
        self._answers, self._log = answers, log

    def cursor(self) -> _Cursor:
        return _Cursor(self._answers, self._log)


class _Cancelled(Exception):
    error_name = "SERVER_SHUTTING_DOWN"


def _reader(answers: list[Any], log: list[str], connects: list[int]) -> TrinoReader:
    def connect() -> _Connection:
        connects.append(1)
        return _Connection(answers, log)

    binding = bind("s", _mounted("sales_mysql", "ontmount", None), [MYSQL])
    return TrinoReader("db", [binding], connect, row_limit=2)


def test_a_statement_trino_cancels_runs_once_more_on_a_new_connection() -> None:
    log: list[str] = []
    connects: list[int] = []
    reader = _reader([_Cancelled("restart"), [(1, 2)]], log, connects)
    frame = reader.execute("SELECT 1")
    assert frame.to_dict(orient="records") == [{"a": 1, "b": 2}]
    assert (log, len(connects)) == (["SELECT 1", "SELECT 1"], 2)

    with pytest.raises(_Cancelled):
        _reader([_Cancelled("x"), _Cancelled("y")], [], []).execute("SELECT 1")
    with pytest.raises(ValueError):
        _reader([ValueError("PERMISSION_DENIED"), [(1, 2)]], [], []).execute("SELECT 1")


def test_rows_past_the_limit_are_not_read() -> None:
    log: list[str] = []
    reader = _reader([[(1, 1), (2, 2), (3, 3)]], log, [])
    assert len(reader.execute("SELECT a, b FROM t")) == 2
    assert log[-1] == "cancel"


def test_qualify_answers_the_tables_binding_by_schema_or_alone() -> None:
    reader = _reader([], [], [])
    assert reader.qualify("s", "orders").startswith('(SELECT "OrderID" AS "order_id"')
    assert reader.qualify(None, "ORDERS") == reader.qualify("s", "orders")
    with pytest.raises(LookupError):
        reader.qualify("s", "missing")


def test_bindings_are_read_for_the_graphs_feature_groups_and_unreadable_ones_left_out() -> (
    None
):
    from auto_ontology.hopsworks.tests.fakes import FakeFeatureStore

    store = FakeFeatureStore(
        catalog_list=[
            {
                "name": "ontmount__sales_mysql",
                "connectorType": "mysql",
                "createdFromDataSource": "sales_mysql",
            }
        ]
    )
    store.add(_mounted("sales_mysql", "ontmount", None))
    store.add(cached_group("web_events", 2))
    store.add(
        FeatureGroupInfo(**{**_mounted("crm_pg", None, None).__dict__, "name": "leads"})
    )
    bindings = bindings_of(
        store,
        [
            {
                "schema_name": "sales_mysql",
                "feature_group": "orders",
                "feature_group_version": 1,
            },
            {
                "schema_name": "feature_groups",
                "feature_group": "web_events",
                "feature_group_version": 2,
            },
            {
                "schema_name": "crm_pg",
                "feature_group": "leads",
                "feature_group_version": 1,
            },
            {
                "schema_name": "crm_pg",
                "feature_group": "gone",
                "feature_group_version": 1,
            },
        ],
    )
    assert [(b.schema, b.name) for b in bindings] == [
        ("sales_mysql", "orders"),
        ("feature_groups", "web_events"),
    ]
