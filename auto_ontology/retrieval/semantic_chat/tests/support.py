# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The wwi system as chat sees it after compile: the graph with its mirror of
the served build, a fake gateway serving the generated project, a scripted
strong model and a clock that moves only when slept."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import BaseMessage

from auto_ontology.dal.tests.builders import Ontology
from auto_ontology.hopsworks import semantic_generate as g
from auto_ontology.hopsworks.semantic_mirror import mirror
from auto_ontology.hopsworks.semantic_project import Project
from auto_ontology.hopsworks.tests.fakes import STORE
from auto_ontology.hopsworks.tests.semantic_fakes import (
    FakeSemanticProject,
    build_graph,
    relations,
    serving_wwi,
    wwi_schema,
)
from auto_ontology.retrieval.semantic_chat.chat import Question, SemanticChat
from auto_ontology.retrieval.semantic_chat.drafts import Clock
from auto_ontology.retrieval.semantic_chat.plan import (
    DraftMetric,
    PlanFilter,
    SemanticPlan,
)
from auto_ontology.retrieval.semantic_chat.retrieve import Retriever
from auto_ontology.store import cypher


class FakeClock(Clock):
    def __init__(self) -> None:
        self.time = 0.0
        self.slept: list[float] = []
        super().__init__(self._sleep, lambda: self.time)

    def _sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.time += seconds


def schema(pii: Sequence[tuple[str, str]] = ()) -> g.Schema:
    """The wwi schema with the columns ``pii`` names tagged PII."""
    tagged = set(pii)
    base = wwi_schema()
    return g.Schema(
        tuple(
            dataclasses.replace(
                table,
                columns=tuple(
                    dataclasses.replace(column, pii=(table.name, column.name) in tagged)
                    for column in table.columns
                ),
            )
            for table in base.tables
        ),
        base.joins,
    )


def wwi_system(
    pii: Sequence[tuple[str, str]] = (), **project: Any
) -> tuple[FakeSemanticProject, dict[tuple[str, str], str]]:
    """The bound graph as ingest, compile and the mirror leave it for the
    generated wwi project, and a project that serves that project."""
    made = schema(pii)
    columns = build_graph(Ontology(), made, STORE)
    fake = serving_wwi(relations=relations(made), **project)
    if fake.deployment_mode == "PINNED":
        fake.promote(fake.builds[-1].id)
    mirror(Project(fake))
    return fake, columns


def metric_id(name: str) -> str:
    [row] = cypher.read("MATCH (m:Metric {name: $name}) RETURN m.id AS id", name=name)
    return str(row["id"])


def meaning(
    found: Mapping[str, Sequence[str]],
) -> Callable[[str], list[dict[str, Any]]]:
    """A search by meaning that finds the metrics ``found`` lists for a word
    the question holds, as the vectors would."""

    def search(question: str) -> list[dict[str, Any]]:
        hits = []
        for word, names in found.items():
            if word in question.lower():
                hits += [
                    {"label": "Metric", "id": metric_id(name), "name": name}
                    for name in names
                ]
        return hits

    return search


@dataclass
class FakeAsk:
    """The strong model: the replies in order, recording what it was asked."""

    replies: list[SemanticPlan | None]
    asked: list[list[BaseMessage]] = field(default_factory=list)

    def __call__(
        self, messages: list[BaseMessage], schema: type[SemanticPlan]
    ) -> SemanticPlan | None:
        assert schema is SemanticPlan
        self.asked.append(list(messages))
        return self.replies.pop(0)

    def prompt(self, index: int = 0) -> str:
        return str(self.asked[index][-1].content)


def reply(kind: str = "metric_query", **fields: Any) -> SemanticPlan:
    filters = [
        f
        if isinstance(f, PlanFilter)
        else PlanFilter(group_by=f[0], op=f[1], value=f[2])
        for f in fields.pop("filters", [])
    ]
    values: dict[str, Any] = {
        "kind": kind,
        "metrics": [],
        "group_by": [],
        "filters": filters,
        "where": [],
        "having": [],
        "order_by": [],
        "limit": None,
        "time_start": None,
        "time_end": None,
        "every_row": False,
        "draft": None,
        "missing": None,
        "answer": None,
        "counts": None,
        "refers_to": None,
        "chart": None,
        "explanation": "",
    }
    values.update(fields)
    return SemanticPlan(**values)


def draft(**fields: Any) -> DraftMetric:
    values: dict[str, Any] = {
        "name": "stock_value",
        "label": "Stock value",
        "description": "The value of the stock on hand at unit price.",
        "type": "simple",
        "semantic_model": "sales_products",
        "agg": "sum",
        "expr": "stock_on_hand * unit_price",
        "agg_time_dimension": None,
        "numerator": None,
        "denominator": None,
        "metrics": [],
        "filter": None,
    }
    values.update(fields)
    return DraftMetric(**values)


def chat(
    fake: FakeSemanticProject,
    ask: FakeAsk,
    *,
    search: Callable[[str], list[dict[str, Any]]] | None = None,
    clock: FakeClock | None = None,
    **options: Any,
) -> SemanticChat:
    options.setdefault("cite", None)
    options.setdefault("write", None)
    return SemanticChat(
        open_project=lambda: Project(fake),
        ask=ask,
        retriever=Retriever(search=search or (lambda question: [])),
        clock=clock or FakeClock(),
        today=lambda: "2026-12-01",
        **options,
    )


def events(chat_: SemanticChat, text: str, **question: Any) -> list[dict[str, Any]]:
    return list(chat_.stream(Question(question=text, **question)))


def result(found: list[dict[str, Any]]) -> dict[str, Any]:
    [last] = [event for event in found if event["type"] in ("result", "error")]
    assert last["type"] == "result", last
    return last["answer"]
