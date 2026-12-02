# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Resolve contextual chat follow-ups before the question is planned."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, ConfigDict, Field

from auto_ontology.utils.llm_invoke import invoke_with_structured_output

logger = logging.getLogger(__name__)


class FollowUpResolutionModel(BaseModel):
    """Contextualize the current user question against completed prior turns."""

    model_config = ConfigDict(
        extra="forbid", validate_assignment=True, str_min_length=1
    )

    is_follow_up: bool = Field(
        ...,
        description="Whether the current question depends on prior conversation context.",
    )
    standalone_question: str = Field(
        ...,
        min_length=1,
        description=(
            "A complete standalone question. It must equal the current question "
            "when the question is independent."
        ),
    )


def create_follow_up_resolution_prompt(
    *, question: str, conversation_history: str
) -> str:
    """Build the prompt that turns a contextual follow-up into a standalone query."""

    return f"""
You resolve conversational follow-up questions for a data assistant.

Use only the completed conversation turns below. Never invent a table, filter,
entity, metric, date range, or other constraint that is not present in the
current question or the history.

Return:
- is_follow_up=true only when the current question depends on prior context,
  such as pronouns, omitted subjects, "same", "also", "instead", "what about",
  or a modification to the preceding request.
- standalone_question as a complete, natural-language question containing all
  context needed to answer the current request.
- For an independent question, set is_follow_up=false and copy the current
  question unchanged into standalone_question.

Do not answer the question and do not generate SQL.

COMPLETED CONVERSATION HISTORY:
{conversation_history}

CURRENT QUESTION:
{question}
""".strip()


def _format_history(history: Sequence[Mapping[str, Any]]) -> str:
    blocks: list[str] = []
    for index, turn in enumerate(history, start=1):
        sql = (turn.get("sql_code") or "").strip()
        semantic = turn.get("semantic_query")
        block = (
            f"Turn {index}\n"
            f"User: {(turn.get('question') or '').strip()}\n"
            f"Assistant: {(turn.get('response') or '').strip()}"
        )
        if semantic:
            block += (
                f"\nSemantic query: {json.dumps(semantic, sort_keys=True, default=str)}"
            )
        elif sql:
            block += f"\nFinal SQL: {sql}"
        blocks.append(block)
    return "\n\n".join(blocks)


def resolve_follow_up(
    *,
    question: str,
    history: Sequence[Mapping[str, Any]],
    llm: BaseChatModel | None,
) -> tuple[bool, str]:
    """Return ``(is_follow_up, processing_question)`` with safe fallback."""

    if not history or llm is None:
        return False, question

    prompt = create_follow_up_resolution_prompt(
        question=question,
        conversation_history=_format_history(history),
    )
    try:
        result = invoke_with_structured_output(
            llm, [HumanMessage(content=prompt)], FollowUpResolutionModel
        )
    except Exception:  # noqa: BLE001 — context is optional; chat must still run
        logger.exception("Follow-up resolution failed; using original question")
        return False, question

    if result is None:
        logger.warning("Follow-up resolution returned no result")
        return False, question

    standalone = result.standalone_question.strip()
    if not result.is_follow_up:
        # Enforce the contract locally instead of allowing an independent
        # question to be silently changed by the model.
        return False, question
    return True, standalone or question


__all__ = ["resolve_follow_up"]
