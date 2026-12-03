# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Which system Term a document's term is, in order of precedence, and the
taxonomy's cycles."""

from __future__ import annotations

import pytest

from auto_ontology.documents.extraction import nearest_by
from auto_ontology.documents.items import (
    Citation,
    Synonym,
    SystemTerm,
    TermItem,
    name_key,
)
from auto_ontology.documents.matching import (
    Names,
    Question,
    by_the_run,
    match_terms,
    resolve,
)
from auto_ontology.documents.taxonomy import kept
from auto_ontology.documents.tests.fakes import embedding

CITED = Citation("p", "q")
SYSTEM = (
    SystemTerm("t-order", "Sales Order", "One order.", ("SO",)),
    SystemTerm("t-customer", "Customer", "Who buys.", ("buyer",)),
    SystemTerm("t-revenue", "Revenue", "Money in.", ()),
)


def term(name: str, definition: str = "d", *synonyms: str) -> TermItem:
    return TermItem(name, definition, tuple(Synonym(s) for s in synonyms), CITED)


def test_names_compare_folded_and_without_a_plural_s() -> None:
    assert name_key("Sales orders") == name_key("sales order") == "sales order"
    assert name_key("Address") == "address"
    assert name_key("  Kundkategori. ") == "kundkategori"
    assert name_key("Område") == "omrade"


def test_a_name_beats_a_synonym_and_a_synonym_beats_meaning() -> None:
    asked: list[list[Question]] = []

    def confirm(questions):
        asked.append(list(questions))
        return [q.candidates[0].id for q in questions]

    matched, counts = match_terms(
        [
            term("sales orders"),
            term("SO"),
            term("Client", "d", "customer"),
            term("Turnover", "Money in from sales."),
            term("Pick list", "zzz"),
        ],
        SYSTEM,
        nearest=lambda text: (
            [("t-revenue", 0.9)] if "Turnover" in text else [("t-order", 0.1)]
        ),
        confirm=confirm,
    )

    assert [t.match for t in matched] == [
        "t-order",
        "t-order",
        "t-customer",
        "t-revenue",
        None,
    ]
    assert (counts.by_name, counts.by_synonym, counts.by_meaning, counts.new) == (
        1,
        2,
        1,
        1,
    )
    assert [[q.term.name for q in batch] for batch in asked] == [["Turnover"]]
    assert counts.calls == 1


def test_meaning_needs_the_model_and_no_answer_is_no_match() -> None:
    matched, counts = match_terms(
        [term("Turnover")],
        SYSTEM,
        nearest=lambda text: [("t-revenue", 0.95)],
        confirm=lambda questions: [None],
    )
    assert matched[0].match is None and counts.new == 1
    matched, counts = match_terms([term("Turnover")], SYSTEM)
    assert matched[0].match is None and counts.calls == 0


def test_a_term_of_the_run_that_matched_names_the_terms_that_did_not() -> None:
    """The glossary's Sales order and Customer match by name and list order
    and client; the handbook's Order, and Account holder, which lists
    client, match nothing of the system's, and are those Terms. Note is a
    synonym of terms matched to two Terms, so it stays unmatched."""
    glossary, _ = match_terms(
        [
            term("Sales order", "d", "order", "note"),
            term("Customer", "d", "client", "note"),
            term("Turnover"),
        ],
        SYSTEM,
    )
    handbook, _ = match_terms(
        [term("Order"), term("Account holder", "d", "client"), term("Note")], SYSTEM
    )
    assert [t.match for t in [*glossary, *handbook]] == [
        "t-order",
        "t-customer",
        None,
        None,
        None,
        None,
    ]

    glossary, handbook = by_the_run([glossary, handbook])

    assert [(t.match, t.matched_by) for t in [*glossary, *handbook]] == [
        ("t-order", "name"),
        ("t-customer", "name"),
        (None, None),
        ("t-order", "synonym"),
        ("t-customer", "synonym"),
        (None, None),
    ]


@pytest.mark.parametrize("synonyms", [("client", "order"), ("order", "client")])
def test_a_term_whose_names_the_run_gives_two_terms_matches_neither(
    synonyms: tuple[str, ...],
) -> None:
    """The glossary's Sales order lists order and its Customer lists
    client; the handbook's Account desk lists both, in either order, so the
    run says nothing of which Term it is."""
    glossary, _ = match_terms(
        [term("Sales order", "d", "order"), term("Customer", "d", "client")], SYSTEM
    )
    handbook, _ = match_terms([term("Account desk", "d", *synonyms)], SYSTEM)

    _, (desk,) = by_the_run([glossary, handbook])

    assert (desk.match, desk.matched_by) == (None, None)


def test_a_relation_end_resolves_by_name_or_synonym_only() -> None:
    names = Names(SYSTEM)
    own = {name_key("Backorder"): "t-back"}
    assert resolve("customers", names, own) == "t-customer"
    assert resolve("Buyer", names, own) == "t-customer"
    assert resolve("backorders", names, own) == "t-back"
    assert resolve("Corporate customer", names, own) is None


def test_nearest_embeds_the_system_once_and_ranks_by_cosine() -> None:
    texts: list[str] = []

    def embed(batch: list[str]) -> list[list[float]]:
        texts.extend(batch)
        return [embedding(t) for t in batch]

    nearest = nearest_by(embed, SYSTEM)
    first = nearest("Revenue: Money in.")
    nearest("Customer: who buys")
    assert first[0][0] == "t-revenue"
    assert len(texts) == len(SYSTEM) + 2


def test_a_cycle_and_a_self_statement_are_refused_and_the_rest_kept() -> None:
    existing = [("milestone", "activity"), ("activity", "task")]
    assert kept(
        existing,
        [
            ("task", "milestone"),
            ("task", "project"),
            ("project", "milestone"),
            ("x", "x"),
            ("project", "task"),
            ("project", "programme"),
        ],
    ) == [False, True, False, False, False, True]


def test_a_translation_the_document_gives_finds_the_term_by_meaning() -> None:
    asked: list[str] = []

    def nearest(text: str) -> list[tuple[str, float]]:
        asked.append(text)
        return [("t-order", 0.9)] if text == "customer order" else [("t-order", 0.1)]

    matched, counts = match_terms(
        [
            TermItem(
                "Försäljningsorder",
                "En kunds beställning.",
                (Synonym("order"), Synonym("customer order", "en")),
                CITED,
            )
        ],
        SYSTEM,
        nearest=nearest,
        confirm=lambda questions: [q.candidates[0].id for q in questions],
    )

    assert matched[0].match == "t-order" and counts.by_meaning == 1
    assert asked == [
        "Försäljningsorder (order, customer order): En kunds beställning.",
        "customer order",
    ]
