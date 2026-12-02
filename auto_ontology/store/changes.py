# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Whether a step of a writer changed the bound graph or its vectors.

A job's publication point publishes only what changed
(:func:`auto_ontology.jobs.runtime.publish_changes`). The graph's answer
rests on plan D29: every node and relationship a write creates gets an
``at`` from the write, and a write that changes one restamps its ``at``,
where one that leaves it as it was keeps it (``cypher.changing``). So a
step changed the graph when a node or relationship has an ``at`` from the
step, or the step deleted one, which changes a count of a label or a type.
The ``Ontology`` node carries no provenance and is compared whole. The
vectors' answer is the bound store's write count
(:attr:`~auto_ontology.vectors.store.VectorsStore.writes`).

A write that changes a property without restamping breaks D29, and this
module then misses it: the change rides along with the next publication, or
is dropped with the candidate when the job ends.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from auto_ontology.store import context, graph_schema


@dataclass(frozen=True)
class Changes:
    """What a step changed: the graph, the vectors bound with it."""

    graph: bool = False
    vectors: bool = False


@dataclass(frozen=True)
class Mark:
    """The bound graph and vectors where a step starts (:func:`mark`)."""

    at: datetime
    labels: dict[str, int]
    types: dict[str, int]
    ontology: dict[str, Any]
    #: ``None`` when the binding carries no vectors written in this process.
    vectors: int | None


def _read(statement: str, **parameters: Any) -> list[dict[str, Any]]:
    return context.graph().read(statement, parameters)


def _counts() -> tuple[dict[str, int], dict[str, int], dict[str, Any]]:
    labels = {
        row["label"]: row["n"]
        for row in _read(
            "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n"
        )
    }
    types = {
        row["type"]: row["n"]
        for row in _read("MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS n")
    }
    found = _read(
        "MATCH (o:Ontology {id: $id}) RETURN properties(o) AS p",
        id=graph_schema.ONTOLOGY_ID,
    )
    return labels, types, found[0]["p"] if found else {}


def _vector_writes() -> int | None:
    store = getattr(context.vectors(), "store", None)
    return getattr(store, "writes", None)


def mark() -> Mark:
    """Where the step about to run starts. Raises
    :class:`~auto_ontology.store.context.GraphNotBoundError` without a
    binding; reads only, so any binding will do."""
    at = datetime.now(UTC)
    labels, types, ontology = _counts()
    return Mark(at, labels, types, ontology, _vector_writes())


def since(start: Mark) -> Changes:
    """What the bound graph and vectors hold that they did not at
    ``start``."""
    labels, types, ontology = _counts()
    graph = (labels, types, ontology) != (start.labels, start.types, start.ontology)
    if not graph:
        stamped = _read(
            "MATCH (n) WHERE n.at >= $at RETURN n.id AS id LIMIT 1", at=start.at
        ) or _read(
            "MATCH ()-[r]->() WHERE r.at >= $at RETURN 1 AS r LIMIT 1", at=start.at
        )
        graph = bool(stamped)
    vectors = _vector_writes()
    return Changes(graph=graph, vectors=vectors != start.vectors)
