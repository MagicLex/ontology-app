# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Pydantic models for the entity-coverage pipeline."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from auto_ontology.utils.llm_invoke import StrictLLMOutputModel


class QuestionExtractionLiteModel(StrictLLMOutputModel):
    """Sanitize + entity extraction only (no subject / used_glossary_names)."""

    sanitized_question: str = Field(
        ...,
        description=(
            "Concise, SQL-ready rewrite of the user's request. "
            "Preserve factual constraints and remove narrative fluff."
        ),
    )
    required_entity_name: list[str] = Field(
        ...,
        description=(
            "Concepts present in the completed sanitized question that refer to "
            "database entities. Do not extract directly from supporting context. "
            "When words describe a single filterable item, keep them in one "
            "phrase instead of splitting. Keep brand names, product names, and "
            "descriptive named constants; omit numeric literals, dates, and "
            "number-based thresholds."
        ),
    )


class QuestionExtractionModel(QuestionExtractionLiteModel):
    """Full sanitize + entity extraction structured output."""

    subject: str = Field(
        ...,
        description=(
            "Main subject of the question - the single thing the user is asking "
            "about, resolved through the glossary when the question uses a "
            "shortcut. Excludes filters, aggregations, and date qualifiers."
        ),
    )
    used_glossary_names: list[str] = Field(
        ...,
        description=(
            "Names of glossary entries used to interpret the question. "
            "Return each name exactly as it appears in the glossary, or an "
            "empty list when no glossary definition applies."
        ),
    )


class EntityCoverageResponse(BaseModel):
    """Final response for the entity-coverage pipeline."""

    model_config = ConfigDict(extra="forbid")

    coverage: float = Field(..., ge=0.0, le=1.0)
    candidates: list[dict[str, Any]]
    uncovered_entities: list[str] | None = Field(
        default=None,
        description=(
            "Extracted entities with no covering candidate. Only present when "
            "``return_uncovered_entities=True`` on the import payload."
        ),
    )


class CombinedCandidateFilterModel(BaseModel):
    """LLM structured output for filtering custom analyses and metrics in one call."""

    model_config = ConfigDict(extra="forbid")

    custom_analysis_ids: list[str] = Field(
        ...,
        description="IDs of custom analyses to KEEP. Empty list if none are relevant.",
    )
    metric_ids: list[str] = Field(
        ...,
        description="IDs of metrics to KEEP. Empty list if none are relevant.",
    )


__all__ = [
    "CombinedCandidateFilterModel",
    "QuestionExtractionLiteModel",
    "QuestionExtractionModel",
    "EntityCoverageResponse",
]
