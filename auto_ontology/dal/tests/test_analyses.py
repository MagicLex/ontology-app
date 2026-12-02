# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""CustomAnalysis, the suggested questions.

A CustomAnalysis is a suggested question with the semantic-layer query that
answers it (:mod:`auto_ontology.dal.custom_analyses`); the reads of its
states are in :mod:`.test_suggestions`.

Built and read through the public surface
(:mod:`auto_ontology.dal.tests.builders`), so it runs on both stores.
"""

from __future__ import annotations

from typing import Any

import pytest

from auto_ontology.dal import custom_analyses as ca
from auto_ontology.dal.schema import ANALYSIS_STATE_CERTIFIED
from auto_ontology.dal.tests.builders import Ontology
from auto_ontology.vectors import render


class World:
    def __init__(self, ontology: Ontology) -> None:
        self.ontology = ontology
        self.prefix = ontology.prefix

    def analysis(self, name: str, *, description: str | None = None) -> str:
        """A suggested analysis that asks for the metric ``revenue``."""
        return self.ontology.custom_analysis(
            f"{self.prefix}-{name}",
            structured_query={"database": self.prefix, "metrics": ["revenue"]},
            description=description,
        )


@pytest.fixture
def world(ontology: Ontology) -> World:
    return World(ontology)


def _analysis_docs(analysis_id: str) -> list[dict[str, Any]]:
    """The documents the CustomAnalysis renderer makes of *analysis_id*: each
    row's text and its metadata's name, label and id."""
    return [
        {
            "text": row["text"],
            **{name: row["metadata"][name] for name in ("name", "label", "id")},
        }
        for row in render.rows(render.CUSTOM_ANALYSIS, [analysis_id])
    ]


# --------------------------------------------------------------------------
# CustomAnalysis: reads
# --------------------------------------------------------------------------


def test_find_by_name_excludes_the_analysis_being_edited(world) -> None:
    analysis = world.analysis("revenue")
    assert ca.find_analysis_by_name(f"{world.prefix}-revenue", analysis) is None
    assert ca.find_analysis_by_name(f"{world.prefix}-revenue", None) == {
        "id": analysis,
        "name": f"{world.prefix}-revenue",
    }


def test_the_list_finds_a_name_by_part_in_any_case(world) -> None:
    world.analysis("Revenue by month")
    world.analysis("churn")

    found = ca.list_custom_analyses(search="REVENUE BY")

    assert [row["name"] for row in found] == [f"{world.prefix}-Revenue by month"]
    assert ca.count_custom_analyses(search="REVENUE BY") == 1


# --------------------------------------------------------------------------
# CustomAnalysis: embedding docs
# --------------------------------------------------------------------------


def test_analysis_doc_text_is_reproduced_exactly(world) -> None:
    """Changing a separator silently invalidates every stored vector."""
    analysis = world.analysis("revenue", description="total revenue")
    ca.set_suggestion_state(analysis, ANALYSIS_STATE_CERTIFIED)

    assert _analysis_docs(analysis) == [
        {
            "text": (
                f"custom_analysis: {world.prefix}-revenue, "
                "description: total revenue, semantic_query: metrics revenue"
            ),
            "name": f"{world.prefix}-revenue",
            "label": "CustomAnalysis",
            "id": analysis,
        }
    ]


def test_a_blank_analysis_description_is_omitted(world) -> None:
    analysis = world.analysis("revenue", description="   ")
    ca.set_suggestion_state(analysis, ANALYSIS_STATE_CERTIFIED)
    text = _analysis_docs(analysis)[0]["text"]
    assert "description:" not in text


def test_the_project_copy_admits_the_analyses_the_list_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from auto_ontology.store.allowlist import ALLOWLIST

    listed = ca.listed
    asked: list[str] = []

    def recorded(variable: str) -> str:
        asked.append(variable)
        return listed(variable)

    monkeypatch.setattr(ca, "listed", recorded)
    ca.list_custom_analyses()
    ca.count_custom_analyses()

    assert ALLOWLIST.where["CustomAnalysis"] is listed
    assert asked == ["ca", "ca"]
