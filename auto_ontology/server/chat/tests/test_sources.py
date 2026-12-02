# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The record of where an answer came from, built from a fake run's outcome,
and the pump that puts it on the run's last event and in the stored turn."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime
from typing import Any, Iterator

import pytest

from auto_ontology.server.chat import router, sources, worker
from auto_ontology.server.models import (
    AnswerSources,
    SourceModels,
    SourceSemanticQuery,
)

ASKED = datetime(2026, 11, 29, 10, 0, 0, tzinfo=UTC)
ANSWERED = datetime(2026, 11, 29, 10, 0, 14, tzinfo=UTC)

ANSWER_SQL = 'SELECT first_name, count(*) AS rentals FROM "pagila"."rental" GROUP BY 1'
SEMANTIC_QUERY = {
    "project": "pagila_ontology",
    "build": 12,
    "kind": "metric_query",
    "request": {"metrics": ["rentals"], "group_by": ["customer__first_name"]},
    "sql": ANSWER_SQL,
    "rows": 3,
}


def test_an_answer_without_a_query_has_no_semantic_query() -> None:
    record = sources.build_sources(
        question="Hello there",
        started_at=ASKED,
        finished_at=ANSWERED,
        models=SourceModels(reasoning_llm="r-model"),
    )

    assert record.semantic_query is None
    assert record.models.reasoning_llm == "r-model"


def test_a_saved_query_run_names_its_semantic_project_and_build() -> None:
    record = sources.build_sources(
        question="Revenue by country?",
        started_at=ASKED,
        finished_at=ANSWERED,
        semantic_query=SourceSemanticQuery(
            project="sales_retail", saved_query="by_country", build=7
        ),
        ontology_generation=None,
    )

    assert record.semantic_query.model_dump(exclude_none=True) == {
        "project": "sales_retail",
        "saved_query": "by_country",
        "build": 7,
    }
    assert record.ontology_generation is None
    assert record.models.model_dump() == {
        "reasoning_llm": None,
        "non_reasoning_llm": None,
        "embedding": None,
    }


def test_the_entity_resolutions_and_a_skip_are_part_of_the_record() -> None:
    resolution = {
        "mention": "I.B.M.",
        "term_id": "term-1",
        "term": "Customer",
        "entity_id": "e-1",
        "canonical_name": None,
        "method": "embedding",
        "score": 0.91,
        "spellings": [
            {
                "database": "crm",
                "schema_name": None,
                "table": "accounts",
                "column": "name",
                "values": ["IBM", "I.B.M."],
            }
        ],
        "omitted": 0,
    }

    record = sources.build_sources(
        question="Orders of I.B.M.?",
        started_at=ASKED,
        finished_at=ANSWERED,
        entity_resolutions=[resolution],
        entity_resolution_skipped="names were not looked up by embedding: timeout",
    )

    stored = record.model_dump(mode="json")
    assert stored["entity_resolutions"] == [resolution]
    assert stored["entity_resolution_skipped"].startswith("names were not looked up")
    assert AnswerSources.model_validate(stored) == record
    assert (
        sources.build_sources(
            question="q", started_at=ASKED, finished_at=ANSWERED
        ).model_dump()["entity_resolutions"]
        == []
    )


def test_the_record_survives_json_as_it_is_stored() -> None:
    record = sources.build_sources(
        question="q",
        started_at=ASKED,
        finished_at=ANSWERED,
        semantic_query=SourceSemanticQuery.model_validate(SEMANTIC_QUERY),
    )
    stored = record.model_dump(mode="json")

    assert stored["started_at"] == "2026-11-29T10:00:00Z"
    assert AnswerSources.model_validate(stored) == record


def test_the_models_come_from_the_runtime_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REASONING_MODEL", "my-reasoner")
    monkeypatch.setenv("NON_REASONING_MODEL", "my-helper")
    monkeypatch.setenv("EMBED_MODEL", "my-embedder")

    assert sources.configured_models().model_dump() == {
        "reasoning_llm": "my-reasoner",
        "non_reasoning_llm": "my-helper",
        "embedding": "my-embedder",
    }


# --------------------------------------------------------------------------
# The pump
# --------------------------------------------------------------------------


@pytest.fixture(name="persisted")
def persisted_fixture(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Assistant-turn writes, captured; the run's surroundings, fixed."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        router, "persist_assistant_result", lambda **kwargs: calls.append(kwargs)
    )
    monkeypatch.setattr(router, "_build_charts_event", lambda *_args: None)
    monkeypatch.setattr(router, "_release", lambda _slot: None)
    monkeypatch.setattr(
        sources, "configured_models", lambda: SourceModels(reasoning_llm="r")
    )
    return calls


def _pump(events: list[dict[str, Any]] | Exception) -> router._Slot:
    """``events`` through the pump, after the worker's sources event."""

    class Worker:
        # The record names the worker's generation.
        generation = "checkpoint-x"

        def events(self) -> Iterator[dict[str, Any]]:
            if isinstance(events, Exception):
                raise events
            yield {
                "type": worker.SOURCES_EVENT,
                "entity_resolutions": [],
                "entity_resolution_skipped": None,
            }
            yield from events

    slot = router._Slot(
        key="alice:conv",
        worker=Worker(),  # type: ignore[arg-type]
        user_id="alice",
        conversation_id=uuid.uuid4(),
        analytics_id="analytics",
        question="Who rented most?",
        client_alive=threading.Event(),
        cancelled=threading.Event(),
        released=threading.Event(),
        started_at=ASKED,
    )
    router._pump(slot)
    return slot


def test_the_result_event_carries_the_record_and_the_turn_stores_it(
    persisted: list[dict[str, Any]],
) -> None:
    slot = _pump(
        [
            {
                "type": "result",
                "answer": {
                    "response": "Mary",
                    "sql_code": ANSWER_SQL,
                    "semantic_query": SEMANTIC_QUERY,
                },
            }
        ]
    )

    [result] = [event for event in slot.buffer if event["type"] == "result"]
    record = AnswerSources.model_validate(result["sources"])
    assert record.question == "Who rented most?"
    assert record.ontology_generation == "checkpoint-x"
    assert record.started_at == ASKED
    assert record.finished_at >= ASKED
    assert record.models.reasoning_llm == "r"
    assert record.semantic_query == SourceSemanticQuery.model_validate(SEMANTIC_QUERY)
    assert persisted[0]["sources"] == result["sources"]


def test_a_failed_run_is_recorded_too(persisted: list[dict[str, Any]]) -> None:
    slot = _pump(
        [
            {
                "type": "sql",
                "node": "semantic_query",
                "sql": ANSWER_SQL,
                "semantic_query": SEMANTIC_QUERY,
            },
            {"type": "error", "message": "The semantic layer could not run it"},
        ]
    )

    [error] = [event for event in slot.buffer if event["type"] == "error"]
    assert error["sources"]["semantic_query"]["sql"] == ANSWER_SQL
    assert persisted[0]["sources"] == error["sources"]


def test_a_worker_that_fails_still_says_when_and_from_what(
    persisted: list[dict[str, Any]],
) -> None:
    slot = _pump(RuntimeError("worker died"))

    [error] = slot.buffer
    assert error["sources"]["semantic_query"] is None
    assert error["sources"]["question"] == "Who rented most?"
    assert persisted[0]["sources"] == error["sources"]


def test_a_record_that_cannot_be_built_does_not_cost_the_answer(
    persisted: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(**_: Any) -> AnswerSources:
        raise ValueError("bad run")

    monkeypatch.setattr(sources, "build_sources", broken)
    slot = _pump([{"type": "result", "answer": {"response": "Mary"}}])

    [result] = slot.buffer
    assert result == {"type": "result", "answer": {"response": "Mary"}}
    assert persisted[0]["response"] == "Mary"
    assert persisted[0]["sources"] is None
