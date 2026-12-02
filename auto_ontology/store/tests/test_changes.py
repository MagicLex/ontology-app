# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What a step changed in the bound graph, from the provenance stamps and the
counts (plan D29): what a job's publication point decides on (finding F4)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from auto_ontology.store import changes, cypher, graph_schema

NOTHING = changes.Changes()

pytestmark = pytest.mark.database


@pytest.fixture(autouse=True)
def _bound(_graph_session: object) -> Iterator[None]:
    from auto_ontology.store.testing import bound_candidate

    with bound_candidate(_graph_session, "pytest"):  # type: ignore[arg-type]
        yield


def _probe(name: str) -> None:
    cypher.write("CREATE (t:Probe {id: $id, name: $id}) SET t += $prov", id=name)


def _described(name: str, description: str) -> None:
    cypher.write(
        "MATCH (t:Probe {id: $id})\n"
        + cypher.changing("t", "SET t.description = $description"),
        id=name,
        description=description,
    )


def test_a_step_that_writes_what_is_there_changes_nothing() -> None:
    _probe("order")
    _described("order", "A purchase.")
    start = changes.mark()

    _described("order", "A purchase.")

    assert changes.since(start) == NOTHING


def test_a_created_a_changed_and_a_deleted_node_are_each_a_change() -> None:
    _probe("order")
    _probe("customer")

    start = changes.mark()
    _probe("product")
    assert changes.since(start).graph

    start = changes.mark()
    _described("order", "A purchase.")
    assert changes.since(start).graph

    start = changes.mark()
    cypher.delete_nodes("Probe", ["customer"])
    assert changes.since(start).graph


def test_a_relationship_and_the_ontology_node_are_changes_too() -> None:
    _probe("order")
    _probe("customer")

    start = changes.mark()
    cypher.write(
        "MATCH (a:Probe {id: 'order'}) MATCH (b:Probe {id: 'customer'})\n"
        "CREATE (a)-[r:RELATED_TO]->(b) SET r += $prov"
    )
    assert changes.since(start).graph

    start = changes.mark()
    cypher.write(
        "MERGE (o:Ontology {id: $id}) SET o.marked = true",
        id=graph_schema.ONTOLOGY_ID,
    )
    assert changes.since(start).graph
