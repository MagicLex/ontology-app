# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The entity-coverage pipeline's payload and the state its steps share."""

from __future__ import annotations

from typing import NotRequired, TypedDict

from langchain_core.language_models import BaseChatModel

from auto_ontology.utils.retriever import Retriever

DEFAULT_MAX_DISTANCE = 0.75


class EntityCoveragePayload(TypedDict):
    """Payload for the entity-coverage agent flow."""

    question: str
    semantic_retriever: NotRequired[Retriever]
    path_state: NotRequired[dict]
    acronyms: NotRequired[list[dict[str, str]]]
    target_db: NotRequired[str]
    max_distance: NotRequired[float]
    return_uncovered_entities: NotRequired[bool]


class AgentState(TypedDict):
    """State passed from step to step."""

    llm: BaseChatModel
    initial_question: str
    evidence: NotRequired[str]
    path_state: dict
    semantic_retriever: NotRequired[Retriever]
    # The Glossary definitions (the ``acronyms`` table). After
    # ``question_extraction``, narrowed to the entries the model used.
    glossary: NotRequired[list[dict[str, str]]]


def get_question_for_processing(state: AgentState) -> str:
    """The question to search with: ``path_state["normalized_question"]``
    once extraction set it, else ``path_state["processing_question"]``, else
    the submitted question."""
    path_state = state.get("path_state", {})
    return (
        path_state.get("normalized_question")
        or path_state.get("processing_question")
        or state.get("initial_question", "")
    )


__all__ = [
    "DEFAULT_MAX_DISTANCE",
    "AgentState",
    "EntityCoveragePayload",
    "get_question_for_processing",
]
