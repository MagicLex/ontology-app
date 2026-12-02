# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Which acronyms a question is given (HWORKS-3942 plan D9): all of a few,
and above the cap those the question names and the nearest by meaning; and
the acronyms' vectors that the nearest are found in."""

from __future__ import annotations

from typing import Any

import pytest

from auto_ontology.retrieval.semantic_chat.acronyms import MAX_ACRONYMS, select


def acronyms(count: int, *named: str) -> list[dict[str, Any]]:
    made = [
        {"id": f"a{i}", "name": f"X{i:03d}", "description": f"Thing {i}"}
        for i in range(count - len(named))
    ]
    made += [
        {"id": f"n{i}", "name": name, "description": f"{name} spelled out"}
        for i, name in enumerate(named)
    ]
    return made


def test_a_few_acronyms_all_go_with_every_question_and_nothing_is_searched() -> None:
    few = acronyms(MAX_ACRONYMS)

    def nearest(question: str, k: int) -> list[str]:
        raise AssertionError("searched")

    assert select("How many orders?", few, nearest) == few


def test_above_the_cap_the_named_ones_then_the_nearest_up_to_the_cap() -> None:
    many = acronyms(500, "SO", "DSO", "Wwi")
    asked: list[tuple[str, int]] = []

    def nearest(question: str, k: int) -> list[str]:
        asked.append((question, k))
        return ["n1", *(f"a{i}" for i in range(100, 140))]

    chosen = select("What is the DSO of wwi customers, so to say?", many, nearest)

    names = [a["name"] for a in chosen]
    assert len(chosen) == MAX_ACRONYMS
    assert {"DSO", "Wwi"} <= set(names) and "SO" not in names
    assert names[-2:] == ["DSO", "Wwi"]
    assert names[:-2] == [f"X{i:03d}" for i in range(100, 100 + MAX_ACRONYMS - 2)]
    assert asked == [("What is the DSO of wwi customers, so to say?", MAX_ACRONYMS)]
    assert select("Is SO late?", many, lambda q, k: [])[0]["name"] == "SO"


def test_a_failed_search_by_meaning_leaves_the_named_ones() -> None:
    many = acronyms(50, "SKU")

    def broken(question: str, k: int) -> list[str]:
        raise ConnectionError("the embedding endpoint is down")

    assert [a["name"] for a in select("Which SKU sells?", many, broken)] == ["SKU"]


@pytest.fixture
def store() -> None:
    from auto_ontology.infra.mysql import store_configured

    if not store_configured():
        pytest.skip("MYSQL_* not set")


def test_an_acronym_has_a_vector_unless_a_person_rejected_it(
    store, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auto_ontology.server.settings import router as settings
    from auto_ontology.store import cypher
    from auto_ontology.vectors import bound as bound_vectors
    from auto_ontology.vectors import render

    refreshed: list[dict[str, Any]] = []
    monkeypatch.setattr(
        bound_vectors, "refresh", lambda ids, **options: refreshed.append(ids)
    )
    made = settings.create_acronym(
        settings.AcronymCreate(name="DSO", description="Days sales outstanding")
    )
    other = settings.create_acronym(
        settings.AcronymCreate(name="ETA", description="Estimated time of arrival")
    )
    cypher.write("MATCH (a:Acronym {id: $id}) SET a.state = 'rejected'", id=other["id"])

    rows = render.rows(render.ACRONYM)

    assert [(r["metadata"]["name"], r["text"]) for r in rows] == [
        ("DSO", "Acronym: DSO. Days sales outstanding")
    ]
    settings.update_acronym(
        made["id"], settings.AcronymUpdate(description="Days sales outstanding")
    )
    settings.delete_acronym(made["id"])
    assert refreshed == [
        {render.ACRONYM: [made["id"]]},
        {render.ACRONYM: [other["id"]]},
        {render.ACRONYM: [made["id"]]},
        {render.ACRONYM: [made["id"]]},
    ]


def test_an_acronym_edit_stands_when_its_vector_cannot_be_refreshed(
    store, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auto_ontology.dal import settings as dal
    from auto_ontology.server.settings import router as settings
    from auto_ontology.vectors import bound as bound_vectors

    def broken(ids: Any, **options: Any) -> None:
        raise ConnectionError("the embedding endpoint is down")

    monkeypatch.setattr(bound_vectors, "refresh", broken)
    made = settings.create_acronym(settings.AcronymCreate(name="SKU"))
    assert dal.find_acronym("SKU")["id"] == made["id"]
