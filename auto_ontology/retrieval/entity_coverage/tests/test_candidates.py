# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from typing import Any, cast

import pytest

from auto_ontology.retrieval.entity_coverage.agents import (
    candidates as candidates_retrieval,
)
from auto_ontology.retrieval.entity_coverage.agents.candidates import (
    CandidateRetrievalAgent,
    _select_candidate_database,
)
from auto_ontology.retrieval.entity_coverage.state import AgentState
from auto_ontology.semantic.constants import LABEL_COLUMN_ATTRIBUTE
from auto_ontology.store.graph_schema import METRIC


def _hit(
    hit_id: str,
    database_name: str | None,
    score: float,
    *,
    query_entity: str | None = None,
) -> dict[str, Any]:
    hit: dict[str, Any] = {
        "id": hit_id,
        "text": hit_id,
        "score": score,
    }
    if database_name is not None:
        hit["database_name"] = database_name
    if query_entity is not None:
        hit["query_entity"] = query_entity
    return hit


def _state(
    entities: list[str],
    *,
    target_db: str | None = None,
    evidence: str | None = None,
) -> AgentState:
    path_state: dict[str, Any] = {"entities": entities}
    if target_db is not None:
        path_state["target_db"] = target_db
    state = {
        "initial_question": "question",
        "llm": object(),
        "path_state": path_state,
        "semantic_retriever": object(),
    }
    if evidence is not None:
        state["evidence"] = evidence
    return cast(AgentState, state)


def test_selects_database_by_entity_coverage_before_total_hits() -> None:
    column_hits = [
        _hit("a-revenue", "db-a", 0.3, query_entity="revenue"),
        _hit("a-region", "db-a", 0.4, query_entity="region"),
        _hit("b-revenue-1", "db-b", 0.1, query_entity="revenue"),
        _hit("b-revenue-2", "db-b", 0.1, query_entity="revenue"),
    ]
    custom_hits = [
        _hit("b-custom-1", "db-b", 0.1),
        _hit("b-custom-2", "db-b", 0.1),
    ]

    selected, _ = _select_candidate_database(column_hits, custom_hits, [])

    assert selected == "db-a"


@pytest.mark.parametrize(
    ("column_hits", "custom_hits", "expected"),
    [
        (
            [
                _hit("a", "db-a", 0.3, query_entity="revenue"),
                _hit("b", "db-b", 0.3, query_entity="revenue"),
            ],
            [_hit("b-custom", "db-b", 0.9)],
            "db-b",
        ),
        (
            [
                _hit("a", "db-a", 0.2, query_entity="revenue"),
                _hit("b", "db-b", 0.4, query_entity="revenue"),
            ],
            [],
            "db-a",
        ),
        (
            [
                _hit("a", "db-a", 0.2, query_entity="revenue"),
                _hit("b", "db-b", 0.2, query_entity="revenue"),
            ],
            [],
            "db-a",
        ),
    ],
)
def test_database_selection_ties_are_deterministic(
    column_hits: list[dict],
    custom_hits: list[dict],
    expected: str,
) -> None:
    selected, _ = _select_candidate_database(column_hits, custom_hits, [])

    assert selected == expected


def test_unscoped_retrieval_filters_database_and_backfills_entities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, str | None]] = []

    def fake_search(
        _retriever: object,
        entity: str,
        label: str,
        _k: int,
        database_name: str | None = None,
    ) -> list[dict]:
        calls.append((entity, label, database_name))
        if database_name == "db-a":
            assert label == LABEL_COLUMN_ATTRIBUTE
            return [_hit(f"a-{entity}", "db-a", 0.1)]
        if label == LABEL_COLUMN_ATTRIBUTE:
            initial_hits = {
                "revenue": [
                    _hit("a-revenue", "db-a", 0.2),
                    _hit("b-revenue", "db-b", 0.1),
                    _hit("missing-db", None, 0.01),
                ],
                "region": [
                    _hit("a-region", "db-a", 0.2),
                    _hit("b-region", "db-b", 0.1),
                ],
                "customer": [_hit("missing-customer-db", None, 0.1)],
            }
            return initial_hits[entity]
        if label == METRIC:
            return [
                _hit("a-metric", "db-a", 0.2),
                _hit("b-metric", "db-b", 0.1),
            ]
        return [
            _hit("a-custom", "db-a", 0.2),
            _hit("a-custom-2", "db-a", 0.3),
            _hit("b-custom", "db-b", 0.1),
        ]

    filtered_inputs: dict[str, list[dict]] = {}

    def fake_filter(
        _llm: object,
        _question: str,
        custom_hits: list[dict],
        metric_hits: list[dict],
    ) -> tuple[list[dict], list[dict]]:
        filtered_inputs["custom"] = custom_hits
        filtered_inputs["metric"] = metric_hits
        return custom_hits, metric_hits

    monkeypatch.setattr(candidates_retrieval, "_search_by_label", fake_search)
    monkeypatch.setattr(candidates_retrieval, "_llm_filter_both", fake_filter)
    monkeypatch.setattr(candidates_retrieval, "custom_analysis_exists", lambda *_: True)

    result = CandidateRetrievalAgent().execute(
        _state(["revenue", "region", "customer"])
    )
    path_state = result["path_state"]

    assert path_state["target_db"] == "db-a"
    for key in (
        "retrieved_column_attributes",
        "retrieved_custom_analyses",
        "retrieved_metrics",
    ):
        assert {hit["database_name"] for hit in path_state[key]} == {"db-a"}

    assert filtered_inputs["custom"] == [
        _hit("a-custom", "db-a", 0.2),
        _hit("a-custom-2", "db-a", 0.3),
    ]
    assert filtered_inputs["metric"] == [_hit("a-metric", "db-a", 0.2)]
    assert ("customer", LABEL_COLUMN_ATTRIBUTE, "db-a") in calls
    assert not any(
        entity in {"revenue", "region"} and database_name == "db-a"
        for entity, label, database_name in calls
        if label == LABEL_COLUMN_ATTRIBUTE
    )

    column_by_id = {hit["id"]: hit for hit in path_state["retrieved_column_attributes"]}
    assert column_by_id["a-customer"]["query_entities"] == ["customer"]
    assert "missing-db" not in column_by_id


def test_explicit_target_db_preserves_existing_search_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, str | None]] = []

    def fake_search(
        _retriever: object,
        entity: str,
        label: str,
        _k: int,
        database_name: str | None = None,
    ) -> list[dict]:
        calls.append((entity, label, database_name))
        return [_hit(f"{label}-{entity}", "db-a", 0.2)]

    monkeypatch.setattr(candidates_retrieval, "_search_by_label", fake_search)
    monkeypatch.setattr(
        candidates_retrieval,
        "_llm_filter_both",
        lambda _llm, _question, custom, metrics: (custom, metrics),
    )
    monkeypatch.setattr(candidates_retrieval, "custom_analysis_exists", lambda *_: True)

    result = CandidateRetrievalAgent().execute(
        _state(["revenue", "region"], target_db="db-a")
    )

    assert len(calls) == 4
    assert {database_name for _, _, database_name in calls} == {"db-a"}
    assert result["path_state"]["target_db"] == "db-a"
    assert len(result["path_state"]["retrieved_column_attributes"]) == 2


def test_full_evidence_adds_column_attribute_vector_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evidence = "Eligible rate equals eligible count divided by total enrollment."
    calls: list[tuple[str, str, int, str | None]] = []

    def fake_search(
        _retriever: object,
        query: str,
        label: str,
        k: int,
        database_name: str | None = None,
    ) -> list[dict]:
        calls.append((query, label, k, database_name))
        if label == LABEL_COLUMN_ATTRIBUTE:
            score = 0.1 if query == evidence else 0.2
            return [_hit("eligible-rate", "db-a", score)]
        return []

    monkeypatch.setattr(candidates_retrieval, "_search_by_label", fake_search)
    monkeypatch.setattr(
        candidates_retrieval,
        "_llm_filter_both",
        lambda _llm, _question, custom, metrics: (custom, metrics),
    )
    monkeypatch.setattr(
        candidates_retrieval, "custom_analysis_exists", lambda *_: False
    )

    result = CandidateRetrievalAgent().execute(
        _state(["eligible rate"], target_db="db-a", evidence=evidence)
    )

    assert (evidence, LABEL_COLUMN_ATTRIBUTE, 3, "db-a") in calls
    hits = result["path_state"]["retrieved_column_attributes"]
    assert len(hits) == 1
    assert hits[0]["id"] == "eligible-rate"
    assert hits[0]["query_evidence"] == evidence
    assert hits[0]["query_entities"] == ["eligible rate"]
