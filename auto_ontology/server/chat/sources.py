# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Where an answer came from and when: the :class:`AnswerSources` record.

:func:`build_sources` turns what a run reported (the query it asked of the
system's semantic project, the entities the question's names resolved to)
and what the app knew when the question was asked (the published ontology,
the configured models) into one record.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from auto_ontology.server.models import (
    AnswerSources,
    SourceEntityResolution,
    SourceModels,
    SourcePassage,
    SourceSemanticQuery,
)


def build_sources(
    *,
    question: str,
    started_at: datetime,
    finished_at: datetime,
    semantic_query: SourceSemanticQuery | None = None,
    ontology_generation: str | None = None,
    models: SourceModels | None = None,
    entity_resolutions: Sequence[Mapping[str, Any]] = (),
    entity_resolution_skipped: str | None = None,
    passages: Sequence[Mapping[str, Any]] = (),
) -> AnswerSources:
    """The record of one answer.

    ``entity_resolutions`` and ``entity_resolution_skipped`` are the chat's
    first phase (:mod:`auto_ontology.server.chat.entity_phase`); ``passages``
    the documents' passages the answer rests on
    (:mod:`auto_ontology.retrieval.semantic_chat.citations`).
    """
    return AnswerSources(
        question=question,
        ontology_generation=ontology_generation,
        semantic_query=semantic_query,
        models=models or SourceModels(),
        entity_resolutions=[
            SourceEntityResolution.model_validate(resolution)
            for resolution in entity_resolutions
        ],
        entity_resolution_skipped=entity_resolution_skipped,
        passages=[SourcePassage.model_validate(passage) for passage in passages],
        started_at=started_at,
        finished_at=finished_at,
    )


def configured_models() -> SourceModels:
    """The model names the runtime configuration resolves to."""
    from auto_ontology.utils.model_config import resolve

    return SourceModels(
        reasoning_llm=resolve("REASONING", "MODEL") or None,
        non_reasoning_llm=resolve("NON_REASONING", "MODEL") or None,
        embedding=resolve("EMBED", "MODEL") or None,
    )


__all__ = [
    "build_sources",
    "configured_models",
]
