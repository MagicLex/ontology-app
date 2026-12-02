# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The compile and resolve statements on a reader whose feature groups read
renamed source columns (plan D37): every statement addresses features, and
the binding maps them to the source's columns on both sides of a join."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from auto_ontology.hopsworks.bindings import Binding
from auto_ontology.hopsworks.tests.fakes import SqliteTrino
from auto_ontology.jobs.resolve import read_values
from auto_ontology.semantic.semantic_fk import _join_probe_sql
from auto_ontology.semantic.visit_enter import (
    calculate_columns_profiling,
    probe_ascending_distinct_values,
)

ORDERS = Binding(
    schema="sales_mysql",
    id=1,
    name="orders",
    version=1,
    feature_store="ontmount_featurestore",
    relation='"ontmount__sales_mysql"."ontmount"."Orders"',
    columns={"order_id": "OrderID", "customer_id": "CustID", "doc": "Doc"},
)
CUSTOMERS = Binding(
    schema="crm_pg",
    id=2,
    name="customers",
    version=1,
    feature_store="ontmount_featurestore",
    relation='"ontmount__crm_pg"."public"."customers"',
    columns={"customer_id": "id", "name": "Full Name"},
)


@pytest.fixture
def reader() -> SqliteTrino:
    return (
        SqliteTrino("ontmount_featurestore")
        .load(
            ORDERS,
            [
                (1, 10, json.dumps({"total": 5, "currency": "EUR"})),
                (2, 10, json.dumps({"total": 7})),
                (3, 11, None),
            ],
        )
        .load(CUSTOMERS, [(10, "Ann"), (11, "Bo"), (12, "Cy")])
    )


def test_the_row_sample_reads_features_and_parses_json_text(
    reader: SqliteTrino,
) -> None:
    table = {"id": "t1", "name": "orders", "schema_name": "sales_mysql"}
    columns = [
        {"name": "order_id", "data_type": "bigint"},
        {"name": "customer_id", "data_type": "bigint"},
        {"name": "doc", "data_type": "json"},
    ]
    stored = {}
    module = "auto_ontology.semantic.visit_enter"
    with (
        patch(f"{module}.store_column_sample_values", lambda t, v: stored.update(v)),
        patch(f"{module}.store_column_uniqueness"),
        patch(f"{module}.store_column_distinct_ratios"),
        patch(f"{module}.store_column_date_formats"),
    ):
        profiling = calculate_columns_profiling(
            table, columns, reader, pii_columns=set()
        )

    assert set(profiling) == {"order_id", "customer_id", "doc"}
    assert profiling["order_id"]["is_unique"] is True
    assert stored["doc"][:2] == ["total [e.g. '5', '7']", "currency [e.g. 'EUR']"]
    (sample,) = reader.executed
    assert sample.startswith('SELECT "order_id", "customer_id", "doc" FROM (SELECT ')
    assert '"OrderID" AS "order_id"' in sample


def test_a_personal_column_is_not_in_the_sample(reader: SqliteTrino) -> None:
    table = {"id": "t2", "name": "customers", "schema_name": "crm_pg"}
    columns = [
        {"name": "customer_id", "data_type": "bigint"},
        {"name": "name", "data_type": "varchar(100)"},
    ]
    module = "auto_ontology.semantic.visit_enter"
    with (
        patch(f"{module}.store_column_sample_values"),
        patch(f"{module}.store_column_uniqueness"),
        patch(f"{module}.store_column_distinct_ratios"),
        patch(f"{module}.store_column_date_formats"),
    ):
        profiling = calculate_columns_profiling(
            table, columns, reader, pii_columns={"name"}, probe_distinct_values=False
        )
    assert set(profiling) == {"customer_id"}
    assert reader.executed[0].startswith('SELECT "customer_id" FROM')


def test_key_probes_and_the_join_check_cross_two_data_sources(
    reader: SqliteTrino,
) -> None:
    assert probe_ascending_distinct_values(
        reader, "crm_pg", "customers", "customer_id"
    ) == [
        10,
        11,
        12,
    ]
    sql = _join_probe_sql(
        reader,
        {"schema_name": "sales_mysql", "table_name": "orders", "name": "customer_id"},
        {
            "schema_name": "crm_pg",
            "table_name": "customers",
            "column_name": "customer_id",
        },
        as_text=False,
    )
    assert len(reader.execute(sql)) == 1
    assert '"CustID" AS "customer_id"' in sql and '"id" AS "customer_id"' in sql
    assert 's."customer_id" = t."customer_id"' in sql
    as_text = _join_probe_sql(
        reader,
        {"schema_name": "sales_mysql", "table_name": "orders", "name": "customer_id"},
        {
            "schema_name": "crm_pg",
            "table_name": "customers",
            "column_name": "customer_id",
        },
        as_text=True,
    )
    assert 'CAST(s."customer_id" AS VARCHAR)' in as_text


def test_entity_resolution_reads_values_by_feature(reader: SqliteTrino) -> None:
    values, complete = read_values(reader, "sales_mysql", "orders", "customer_id", 10)
    assert complete is True
    assert [(text, count) for text, count, _ in values] == [("10", 2), ("11", 1)]


@pytest.mark.parametrize(
    ("trino_type", "text", "excluded", "date"),
    [
        ("varchar(500)", True, False, False),
        ("char(36)", True, False, False),
        ("varchar", True, False, False),
        ("timestamp(0) with time zone", False, True, True),
        ("timestamp(6)", False, True, True),
        ("date", False, True, True),
        ("time(0)", False, True, True),
        ("uuid", False, True, False),
        ("json", False, False, False),
        ("decimal(18,4)", False, False, False),
        ("varbinary", False, False, False),
    ],
)
def test_the_type_branches_read_trinos_type_names(
    trino_type: str, text: bool, excluded: bool, date: bool
) -> None:
    from auto_ontology.semantic.date_format import is_date_type
    from auto_ontology.semantic.visit_enter import (
        _is_excluded_sample_type,
        _is_text_sample_type,
    )
    from auto_ontology.utils.column_types import is_text_type

    assert _is_text_sample_type(trino_type) is text
    assert is_text_type(trino_type) is text
    assert _is_excluded_sample_type(trino_type) is excluded
    assert is_date_type(trino_type) is date
