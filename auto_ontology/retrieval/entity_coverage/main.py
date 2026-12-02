# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Entry point for the entity-coverage pipeline."""

from __future__ import annotations

import logging

from auto_ontology.retrieval.entity_coverage.pipeline import create_steps, run
from auto_ontology.retrieval.entity_coverage.state import (
    DEFAULT_MAX_DISTANCE,
    AgentState,
    EntityCoveragePayload,
)
from auto_ontology.utils.llm_invoke import get_llm_client

logger = logging.getLogger(__name__)

try:
    llm_client = get_llm_client()
except (ValueError, EnvironmentError, OSError) as exc:
    logger.error("Failed to initialize LLM client: %s", exc)
    llm_client = None

steps = create_steps()


def _build_state(payload: EntityCoveragePayload) -> AgentState:
    semantic_retriever = payload.get("semantic_retriever")
    if semantic_retriever is None:
        logger.warning(
            "No 'semantic_retriever' in payload — candidate searches will be skipped."
        )

    acronyms = list(payload.get("acronyms") or [])
    initial_path_state = dict(payload.get("path_state") or {})
    max_distance = payload.get("max_distance", DEFAULT_MAX_DISTANCE)
    initial_path_state["max_distance"] = float(max_distance)
    initial_path_state["return_uncovered_entities"] = bool(
        payload.get("return_uncovered_entities", False)
    )
    target_db = payload.get("target_db")
    if target_db:
        initial_path_state["target_db"] = target_db

    state: AgentState = {
        "llm": llm_client,  # type: ignore[typeddict-item]
        "initial_question": payload["question"],
        "path_state": initial_path_state,
        "glossary": acronyms,
    }
    if semantic_retriever is not None:
        state["semantic_retriever"] = semantic_retriever
    return state


def get_coverage_response(payload: EntityCoveragePayload) -> dict:
    """Run the entity-coverage pipeline and return coverage and ranked candidates."""
    if llm_client is None:
        raise RuntimeError("LLM client is not configured.")

    state = _build_state(payload)
    final_state = run(state, steps)

    path_state = final_state.get("path_state", {})
    final_response = path_state.get("final_response")
    if isinstance(final_response, dict):
        return final_response
    return {
        "coverage": 0.0,
        "candidates": [],
    }


__all__ = [
    "get_coverage_response",
    "steps",
    "llm_client",
]
