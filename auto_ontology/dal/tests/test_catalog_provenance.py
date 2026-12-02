# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The catalog group's writes stamp their provenance (plan D29).

What the provenance gate (:class:`.support.ProvenanceGate`) cannot tell
from the graph alone: which source a write path claims, and that a re-ingest
of what did not change leaves the stamps as they were. Each test runs in an
ingest job's binding on a new store of its own; a new operation is started by
naming it on the writer, as a publish would.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from auto_ontology.dal import datasources as ds
from auto_ontology.catalog import write
from auto_ontology.dal.tests import support
from auto_ontology.store import cypher, graph_schema, provenance
from auto_ontology.store.context import graph
from auto_ontology.store.writer import Writer


@pytest.fixture
def job(tmp_path: Path) -> Iterator[Writer]:
    from auto_ontology.infra.mysql import store_configured

    if not store_configured():
        pytest.skip("MYSQL_* not set: the history and the lease are in RonDB")
    with support.graph_job(tmp_path) as writer:
        writer.operation_id = "op-1"
        yield writer


def _node(label: str, **values: object) -> str:
    return cypher.merge_node(graph_schema.node(label), values)


def _stamp(label: str, node_id: str) -> dict[str, Any]:
    props = graph().read(
        f"MATCH (n:{label} {{id: $id}}) RETURN properties(n) AS p", {"id": node_id}
    )[0]["p"]
    return {name: props.get(name) for name in provenance.PROPERTIES}


def _relationships(kind: str) -> list[dict[str, Any]]:
    return [
        {name: row["p"].get(name) for name in ("src", "src_ref", "gen", "at", "refs")}
        for row in graph().read(
            f"MATCH ()-[r:{kind}]->() RETURN properties(r) AS p ORDER BY r.gen"
        )
    ]


def _shop() -> dict[str, str]:
    ids = {"shop": _node("Database", name="shop")}
    ids["public"] = _node("Schema", database_id=ids["shop"], name="public")
    for table, columns in (("orders", ("id", "customer_id")), ("customers", ("id",))):
        ids[table] = _node("Table", schema_id=ids["public"], name=table)
        for column in columns:
            ids[f"{table}.{column}"] = _node("Column", table_id=ids[table], name=column)
    return ids


def _pks(*tables: str) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "table_schema": "public",
                "table_name": table,
                "column_name": "id",
                "ordinal_position": 1,
            }
            for table in tables
        ]
    )


def test_the_catalog_is_stamped_as_the_source_catalog_and_a_patch_by_its_block(
    job: Writer,
) -> None:
    ids = _shop()
    created = _stamp("Table", ids["orders"])
    assert (created["src"], created["gen"], created["by"]) == (
        "source_catalog",
        "op-1",
        job.lease.holder,
    )
    job.operation_id = "op-2"
    with provenance.source(provenance.Source.PERSON, "alice"):
        ds.patch_catalog_node(ids["orders"], {"description": "Every order."})
    patched = _stamp("Table", ids["orders"])
    assert (patched["src"], patched["src_ref"], patched["gen"]) == (
        "person",
        "alice",
        "op-1",
    )
    assert patched["at"] > created["at"]


def test_a_reingest_of_the_same_keys_leaves_the_stamps_and_a_new_key_restamps(
    job: Writer,
) -> None:
    ids = _shop()
    write.populate_pks(_pks("orders", "customers"), "shop")
    keyed = {table: _stamp("Table", ids[table]) for table in ("orders", "customers")}

    job.operation_id = "op-2"
    write.populate_pks(_pks("orders", "customers"), "shop")
    assert {table: _stamp("Table", ids[table]) for table in keyed} == keyed

    job.operation_id = "op-3"
    write.populate_pks(_pks("orders"), "shop")
    assert _stamp("Table", ids["orders"]) == keyed["orders"]
    lost = _stamp("Table", ids["customers"])
    assert lost["gen"] == "op-1" and lost["at"] > keyed["customers"]["at"]


def test_a_foreign_key_is_stamped_and_seeing_it_again_changes_nothing(
    job: Writer,
) -> None:
    _shop()
    fks = pd.DataFrame(
        [
            {
                "table_schema": "public",
                "table_name": "orders",
                "column_name": "customer_id",
                "referenced_schema": "public",
                "referenced_table": "customers",
                "referenced_column": "id",
            }
        ]
    )
    write.populate_fks(fks, "shop")
    [first] = _relationships("FOREIGN_KEY")
    assert (first["src"], first["gen"]) == ("source_catalog", "op-1")

    # Finding F4: an ingest of an unchanged source changes nothing.
    job.operation_id = "op-2"
    write.populate_fks(fks, "shop")
    assert _relationships("FOREIGN_KEY") == [first]
