# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The labelled wwi conversations (``fixtures/wwi_conversations.yaml``)
name only what the generated wwi project serves, and only reply kinds and
chart types chat has: a label that drifts from them would score every
reply wrong."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from auto_ontology.hopsworks.tests.semantic_fakes import FakeCatalog, wwi_generated
from auto_ontology.retrieval.semantic_chat import plan

GRAINS = frozenset({"day", "week", "month", "quarter", "year"})
FIXTURE = Path(__file__).with_name("fixtures") / "wwi_conversations.yaml"
CONVERSATIONS = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))["conversations"]
TURNS = [
    (conversation["name"], number, turn)
    for conversation in CONVERSATIONS
    for number, turn in enumerate(conversation["turns"], start=1)
]


def _catalog() -> FakeCatalog:
    return FakeCatalog({"models/generated.yml": wwi_generated()})


def test_there_are_about_ten_conversations_of_three_to_five_turns() -> None:
    assert 8 <= len(CONVERSATIONS) <= 12
    assert all(3 <= len(c["turns"]) <= 5 for c in CONVERSATIONS)
    assert len({c["name"] for c in CONVERSATIONS}) == len(CONVERSATIONS)


@pytest.mark.parametrize(
    ("name", "number", "turn"), TURNS, ids=[f"{n}-{i}" for n, i, _ in TURNS]
)
def test_a_label_names_what_wwi_serves(
    name: str, number: int, turn: dict[str, Any]
) -> None:
    right = turn["right"]
    assert set(right["kind"]) <= set(plan.KINDS), name
    if right.get("refers_to") is not None:
        assert 1 <= right["refers_to"] < number
    shown = right.get("shown")
    assert shown in (None, "any_chart") or set(shown) <= set(plan.REDRAW_TYPES)
    catalog = _catalog()
    served = {metric.name for metric in catalog.metrics()}
    wanted = right.get("metrics") or {}
    metrics = [*wanted.get("one_of", []), *wanted.get("has", [])]
    assert set(metrics) <= served
    if "same_as" in wanted:
        assert 1 <= wanted["same_as"] < number
    filters = right.get("filters")
    named = [
        *(right.get("group_by") or {}).get("is", []),
        *(right.get("group_by") or {}).get("has", []),
        *(f["group_by"] for f in (filters if isinstance(filters, list) else ())),
    ]
    for metric in metrics[:1]:
        offered = catalog.group_bys([metric])
        for group_by in named:
            assert any(g.name == group_by or _grain_of(g, group_by) for g in offered), (
                f"{metric} has no group-by {group_by}"
            )


def _grain_of(group_by: Any, name: str) -> bool:
    base, _, grain = name.rpartition("__")
    return group_by.name == base and group_by.type == "TIME" and grain in GRAINS
