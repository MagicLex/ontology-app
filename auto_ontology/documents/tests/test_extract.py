# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Extraction by kind with the model faked: the sections, the quote check,
what each kind asks for, and the budget of a run."""

from __future__ import annotations

import re
from typing import Any

import pytest

from auto_ontology.documents import extract, quotes
from auto_ontology.documents.extract import (
    BothAnswer,
    GlossaryAnswer,
    GuideAnswer,
    prompt,
    read_answer,
    sections,
    whole,
)
from auto_ontology.documents.extraction import Pending, extract_documents
from auto_ontology.documents.items import GLOSSARY, GUIDE, SystemTerm
from auto_ontology.documents.model import document_id
from auto_ontology.documents.tests.support import (
    ROOT,
    FakeModel,
    desk_glossary,
    expected,
    oracle_model,
    wwi,
    wwi_snapshot,
)
from auto_ontology.documents.vocabulary import GENERIC, UNDEFINED
from auto_ontology.documents.writes import DocumentInfo


def _labels(user: str) -> dict[str, str]:
    """The passages of a user message, by label."""
    found = re.split(r"^\[(P\d+)\][^\n]*\n", user, flags=re.M)
    return {found[i]: found[i + 1].strip() for i in range(1, len(found), 2)}


def _quoted(user: str, quote: str) -> str:
    return next(label for label, text in _labels(user).items() if quote in text)


def test_the_quote_check_normalises_white_space_only() -> None:
    passages = {"a": "The quantity times the unit price,\nsummed over   the lines."}
    assert quotes.problem("price, summed over the lines.", "a", passages) is None
    assert quotes.problem("price summed over the lines.", "a", passages) == (
        quotes.NOT_IN_PASSAGE
    )
    assert quotes.problem("price,", "b", passages) == quotes.NO_PASSAGE
    assert quotes.problem("  ", "a", passages) == quotes.EMPTY


def test_a_quote_holding_a_personal_identifier_is_dropped() -> None:
    passages = {"a": "Write to anna.berg@example.se or info@example.se."}
    assert quotes.problem("Write to anna.berg@example.se", "a", passages) == (
        quotes.PERSONAL
    )
    assert quotes.problem("or info@example.se.", "a", passages) is None


def test_sections_keep_a_heading_together_and_pack_small_ones() -> None:
    _, passages = wwi("wwi_order_guide.docx")
    assert [len(s.passages) for s in sections(passages)] == [len(passages)]
    small = sections(passages, limit=300)
    assert all(
        len({p.heading for p in s.passages}) == 1
        or sum(len(p.text) for p in s.passages) <= 300
        for s in small
    )
    assert [p for s in small for p in s.passages] == passages
    skipped = sections(passages, skip={passages[0].passage_id})
    assert passages[0] not in [p for s in skipped for p in s.passages]


@pytest.mark.parametrize(
    "kinds, schema, lists",
    [
        ((GLOSSARY,), GlossaryAnswer, ("terms:", "acronyms:", "relations:")),
        ((GUIDE,), GuideAnswer, ("processes:", "rules:", "relations:")),
        ((GLOSSARY, GUIDE), BothAnswer, ("terms:", "processes:", "relations:")),
    ],
)
def test_the_kinds_decide_what_is_asked(kinds, schema, lists) -> None:
    system, found = prompt(kinds)
    assert found is schema
    assert all(name in system for name in lists)
    assert ("processes:" in system) == (GUIDE in kinds)
    assert ("acronyms:" in system) == (GLOSSARY in kinds)


def _glossary_answer(user: str) -> dict[str, Any]:
    customer = expected()["wwi_glossary.pdf"]["terms"][0]
    wwi = expected()["wwi_glossary.pdf"]["acronyms"][0]
    corporate = expected()["wwi_glossary.pdf"]["refused_relationships"][0]
    return {
        "terms": [
            {
                "passage": _quoted(user, "A business that buys"),
                "quote": customer["quote"],
                "name": "Customer",
                "definition": customer["definition"],
                "synonyms": [
                    {"text": "client", "language": None},
                    {"text": "kund", "language": "SV"},
                    {"text": "customer", "language": None},
                ],
                "codes": [],
                "generic": False,
                "reason": "the organisation's word",
            },
            {
                "passage": "P1",
                "quote": "A term the document never states.",
                "name": "Invented",
                "definition": "Made up.",
                "synonyms": [],
                "codes": [],
                "generic": False,
                "reason": "",
            },
        ],
        "acronyms": [
            # Quoted from another passage than the one it names.
            {
                "passage": "P1",
                "quote": wwi["quote"],
                "name": "WWI",
                "expansion": wwi["expansion"],
            },
        ],
        "relations": [
            {
                "passage": _quoted(user, corporate["quote"]),
                "quote": corporate["quote"],
                "kind": "IS_A",
                "source": "Corporate customer",
                "target": "Customer",
                "name": "is",
                "cardinality": "one to one",
                "generic_ends": [],
            },
            {
                "passage": "P1",
                "quote": corporate["quote"],
                "kind": "RELATED_TO",
                "source": "Customer",
                "target": "Sales order",
                "name": None,
                "cardinality": None,
                "generic_ends": [],
            },
        ],
        "processes": [{"passage": "P1", "quote": "x", "name": "x", "steps": []}],
        "rules": [{"passage": "P1", "quote": "x", "text": "x", "about": []}],
    }


def test_an_answer_keeps_what_its_quotes_hold_and_counts_the_rest() -> None:
    _, passages = wwi("wwi_glossary.pdf")
    (section,) = sections(passages)
    user = extract.user_message("wwi_glossary.pdf", section)
    answer = BothAnswer.model_validate(_glossary_answer(user))

    result = read_answer(answer, section, (GLOSSARY,))

    (term,) = result.items.terms
    assert (term.name, [(s.text, s.language) for s in term.synonyms]) == (
        "Customer",
        [("client", None), ("kund", "sv")],
    )
    assert [a.name for a in result.items.acronyms] == ["WWI"]
    assert result.relocated == 1
    (relation,) = result.items.relations
    assert (relation.kind, relation.name, relation.cardinality) == ("IS_A", None, None)
    assert result.items.processes == [] and result.items.rules == []
    assert dict(result.dropped) == {
        "term: quote not in its passage": 1,
        "relation: RELATED_TO without a name": 1,
    }


def _guide_answer(user: str) -> dict[str, Any]:
    process = expected()["wwi_order_guide.docx"]["processes"][0]
    rule = expected()["wwi_order_guide.docx"]["business_rules"][0]
    return {
        "processes": [
            {
                "passage": _quoted(user, process["steps"][0]["quote"]),
                "quote": process["steps"][0]["quote"],
                "name": process["name"],
                "steps": [
                    {
                        "passage": _quoted(user, step["quote"]),
                        "quote": step["quote"],
                        "position": step["order"],
                        "text": step["text"],
                        "role": step["role"],
                        "systems": [step["system"]],
                    }
                    for step in reversed(process["steps"])
                ],
            }
        ],
        "rules": [
            {
                "passage": _quoted(user, rule["quote"]),
                "quote": rule["quote"],
                "text": rule["text"],
                "about": ["Revenue", "status"],
            }
        ],
        "relations": [],
    }


def test_a_guide_gives_ordered_steps_with_their_roles_and_systems() -> None:
    _, passages = wwi("wwi_order_guide.docx")
    (section,) = sections(passages)
    user = extract.user_message("wwi_order_guide.docx", section)

    result = read_answer(
        GuideAnswer.model_validate(_guide_answer(user)), section, (GUIDE,)
    )

    (process,) = result.items.processes
    assert [s.position for s in process.steps] == [1, 2, 3, 4]
    assert [s.role for s in process.steps] == [
        "Salesperson",
        "Credit controller",
        "Salesperson",
        "Warehouse picker",
    ]
    # A role cites a line that names it, here the table of roles.
    texts = {p.passage_id: p.text for p in passages}
    for step in process.steps:
        assert step.role.casefold() in step.role_citation.quote.casefold()
        assert step.role_citation.quote in quotes.normalised(
            texts[step.role_citation.passage_id]
        )
    assert result.items.rules[0].about == ("Revenue", "status")


def _pending(name: str) -> Pending:
    document, passages = wwi(name)
    kinds = tuple(expected()[name]["kinds"])
    return Pending(
        DocumentInfo(document_id(f"{ROOT}/{name}"), f"{ROOT}/{name}", name, kinds, "h"),
        document,
        tuple(passages),
    )


def _answers() -> FakeModel:
    def both(system: str, user: str) -> dict[str, Any]:
        return {
            "terms": [],
            "acronyms": [],
            "processes": [],
            "rules": [],
            "relations": [],
        }

    return FakeModel(
        {
            "GlossaryAnswer": lambda s, u: {
                "terms": [],
                "acronyms": [],
                "relations": [],
            },
            "GuideAnswer": lambda s, u: {"processes": [], "rules": [], "relations": []},
            "BothAnswer": both,
        }
    )


def test_the_budget_stops_the_run_at_a_document_and_the_next_run_goes_on() -> None:
    names = ["wwi_glossary.pdf", "wwi_order_guide.docx", "wwi_handbook.md"]
    pending = [_pending(name) for name in names]
    model = _answers()

    writes, report = extract_documents(pending, wwi_snapshot(), model, budget=1)

    assert [w.document.name for w in writes] == ["wwi_glossary.pdf"]
    assert report.waiting == [f"{ROOT}/{n}" for n in names[1:]]
    assert (report.calls, report.extracted) == (1, 1)

    model = _answers()
    writes, report = extract_documents(pending[1:], wwi_snapshot(), model, budget=5)
    assert [w.document.name for w in writes] == names[1:]
    assert report.waiting == [] and report.calls == 2


def test_a_first_document_larger_than_the_budget_is_extracted_whole() -> None:
    model = _answers()
    pending = [_pending("wwi_order_guide.docx"), _pending("wwi_glossary.pdf")]
    pending[0] = Pending(pending[0].info, pending[0].read, pending[0].passages)

    writes, report = extract_documents(pending, wwi_snapshot(), model, budget=0)

    assert [w.document.name for w in writes] == ["wwi_order_guide.docx"]
    assert report.waiting == [f"{ROOT}/wwi_glossary.pdf"]


def test_a_document_a_model_call_failed_on_is_not_written() -> None:
    document, passages = wwi("wwi_desk_glossary.md", desk_glossary())
    path = f"{ROOT}/desk/wwi_desk_glossary.md"
    desk = Pending(
        DocumentInfo(document_id(path), path, "wwi_desk_glossary.md", (GLOSSARY,), "h"),
        document,
        tuple(passages),
    )
    model = oracle_model(fails_on="Backorder")

    writes, report = extract_documents(
        [desk, _pending("wwi_glossary.pdf")], wwi_snapshot(), model
    )

    assert [w.document.name for w in writes] == ["wwi_glossary.pdf"]
    assert (report.calls, report.failed_calls, report.extracted) == (3, 1, 1)
    assert report.incomplete == [path]
    assert report.dropped["section: the model gave no answer"] == 1


DESK_FIELDS = b"""# Order desk fields

| Fld | Typ | Txt |
|---|---|---|
| order_id | int | The order's number. |
| order_date | date | The day it was taken. |
| status | text | Its status. |
"""


def test_a_header_call_that_failed_before_the_budget_ran_out_is_incomplete() -> None:
    """The desk's field list has a header its words do not settle, which is
    asked before the budget is checked: that call failed, so the list is
    left to the next run as incomplete, and the handbook after it waits."""
    document, passages = wwi("wwi_desk_fields.md", DESK_FIELDS)
    path = f"{ROOT}/desk/wwi_desk_fields.md"
    desk = Pending(
        DocumentInfo(document_id(path), path, "wwi_desk_fields.md", (GLOSSARY,), "h"),
        document,
        tuple(passages),
    )
    model = _answers()
    model.fails_on = "Fld | Typ | Txt"

    writes, report = extract_documents(
        [_pending("wwi_glossary.pdf"), desk, _pending("wwi_handbook.md")],
        wwi_snapshot(),
        model,
        budget=1,
    )

    assert [w.document.name for w in writes] == ["wwi_glossary.pdf"]
    assert (report.calls, report.failed_calls, report.extracted) == (2, 1, 1)
    assert report.incomplete == [path]
    assert report.waiting == [f"{ROOT}/wwi_handbook.md"]


def test_the_dictionary_is_read_in_code_and_only_the_rest_goes_to_the_model() -> None:
    model = _answers()

    writes, report = extract_documents(
        [_pending("wwi_handbook.md")], wwi_snapshot(), model
    )

    ((name, _, user),) = model.asked
    assert name == "BothAnswer"
    assert "Data dictionary" not in user and "The order's number" not in user
    assert "Backorder" in user
    assert (report.dictionary_tables, report.dictionary_columns) == (4, 21)
    assert report.items["descriptions"] == 25
    (write,) = writes
    assert {a.label for a in write.additions} == {"Table", "Column"}


def _dictionary_of_twenty() -> tuple[bytes, dict[str, str]]:
    """A guide followed by the dictionary of twenty tables, three of them
    the system's (wwi's sales tables) and seventeen it lacks; and the text
    that opens each dictionary section, by table."""
    system = {
        "ORDERS": ("sales_orders", ["order_id", "customer_id", "order_date"]),
        "CUSTOMERS": ("sales_customers", ["customer_id", "name", "credit_limit"]),
        "PRODUCTS": ("sales_products", ["product_id", "name", "unit_price"]),
    }
    others = {
        f"T{n:02d}": (f"legacy_t{n:02d}", ["row_id", f"code_{n}", "update_date"])
        for n in range(4, 21)
    }
    lines = [
        "# Order desk handbook",
        "",
        "## 1. Taking an order",
        "",
        "1. The salesperson records the customer's order in the order system.",
        "2. The order system checks the customer's credit limit.",
        "",
        "## 2. Who does what",
        "",
        "| Role | Responsibility |",
        "|---|---|",
        "| Salesperson | Takes and records orders. |",
        "| Credit controller | Releases orders over the credit limit. |",
        "",
        "## 3. Rules",
        "",
        "- An order over the credit limit waits for the credit controller.",
        "- A cancelled order carries no revenue.",
        "",
        "## 4. Data dictionary",
        "",
        "Each table below has its key, its joins and its columns.",
        "",
    ]
    opening: dict[str, str] = {}
    for heading, (table, columns) in {**system, **others}.items():
        opening[table] = f"Rows of the {heading.lower()} table, one per key."
        lines += [
            f"### {heading}: `{table}`",
            "",
            opening[table],
            "",
            f"**Key:** (`{columns[0]}`).",
            "",
            f"- ({columns[0]}) → `{table}` ({columns[0]}). Logical.",
            "",
            "| Column | Type | Key | Description |",
            "|---|---|---|---|",
            *(
                f"| `{column}` | `string` |  | The {column} of a {heading} row. |"
                for column in columns
            ),
            "",
        ]
    return "\n".join(lines).encode(), opening


def test_no_dictionary_section_goes_to_the_model_the_systems_table_or_not() -> None:
    from dataclasses import replace

    from auto_ontology.documents.items import CatalogColumn, CatalogTable

    data, opening = _dictionary_of_twenty()
    document, passages = wwi("desk.md", data)
    snapshot = replace(
        wwi_snapshot(),
        tables=tuple(
            CatalogTable(name, name, tuple(CatalogColumn(f"{name}.{c}", c) for c in cs))
            for name, cs in {
                "sales_orders": ["order_id", "customer_id", "order_date"],
                "sales_customers": ["customer_id", "name", "credit_limit"],
                "sales_products": ["product_id", "name", "unit_price"],
            }.items()
        ),
    )
    model = _answers()
    pending = Pending(
        DocumentInfo(
            document_id(f"{ROOT}/desk.md"),
            f"{ROOT}/desk.md",
            "desk.md",
            (GLOSSARY, GUIDE),
            "h",
        ),
        document,
        tuple(passages),
    )

    (write,), report = extract_documents([pending], snapshot, model)

    sent = "\n".join(user for _, _, user in model.asked)
    assert {name for name, _, _ in model.asked} == {"BothAnswer"}
    for table, text in opening.items():
        assert text not in sent, table
    assert "The row_id of a" not in sent and "| `order_id` |" not in sent
    dictionary = [p for p in passages if ": " in p.heading]
    guide = [p for p in passages if ": " not in p.heading]
    assert all(p.text not in sent for p in dictionary)
    assert all(p.text in sent for p in guide)
    assert "| Salesperson | Takes and records orders. |" in sent
    assert report.calls == len(sections(guide))
    assert (report.dictionary_sections, report.dictionary_passages) == (
        20,
        len(dictionary),
    )
    assert (report.dictionary_tables, report.dictionary_columns) == (3, 9)
    assert report.unmatched == 17
    assert {a.node_id for a in write.additions if a.label == "Table"} == {
        "sales_orders",
        "sales_customers",
        "sales_products",
    }


def test_a_term_the_system_has_by_name_is_an_addition_to_it() -> None:
    def glossary(system: str, user: str) -> dict[str, Any]:
        answer = _glossary_answer(user)
        return {k: answer[k] for k in ("terms", "acronyms", "relations")}

    model = FakeModel({"GlossaryAnswer": glossary})
    snapshot = wwi_snapshot(
        terms=(SystemTerm("t-customer", "customers", "Generated."),)
    )

    (write,), report = extract_documents(
        [_pending("wwi_glossary.pdf")], snapshot, model
    )

    (addition,) = [a for a in write.additions if a.label == "Term"]
    assert (addition.node_id, addition.text) == (
        "t-customer",
        expected()["wwi_glossary.pdf"]["terms"][0]["definition"],
    )
    assert report.matched["by_name"] == 1
    # Corporate customer is only named, as the relation's other end: the
    # relation makes no Term of it.
    assert write.links == []
    assert [n for n in write.nodes if n.label == "Term"] == []
    assert report.refused == {f"relation: {UNDEFINED}": 1}


def test_a_term_a_matched_term_of_the_run_lists_as_a_synonym_is_its_term() -> None:
    """The glossary's Sales order is the system's Sales Order by name and
    lists order as a synonym, so its Order is that Term too, though the Term
    has no synonym and nothing matches by meaning: two additions to one
    Term, and no generic word refused. A Term's synonyms are what compile
    found written in its table's description, which one run has and the
    next may not."""
    sales_order = SystemTerm("t-sales-order", "Sales Order", "Generated.")

    (write,), report = extract_documents(
        [_pending("wwi_glossary.pdf")],
        wwi_snapshot(terms=(sales_order,)),
        oracle_model(),
    )

    added = {a.text: a.matched_by for a in write.additions if a.label == "Term"}
    assert added == {
        "A customer's request for one or more products on one date, taken by "
        "a salesperson.": "name",
        "The order desk's short name for a sales order.": "synonym",
    }
    assert {a.node_id for a in write.additions if a.label == "Term"} == {sales_order.id}
    assert report.matched["by_synonym"] == 1
    assert "Order" not in report.refused_examples.get(GENERIC, [])


@pytest.mark.parametrize(
    "name, given, quote, kept",
    [
        (
            "Frog pallet",
            "is a pallet that carries chiller stock only.",
            "A **frog pallet** is a pallet that carries chiller stock only.",
            "A frog pallet is a pallet that carries chiller stock only.",
        ),
        # The model wrote the rest of the sentence as a sentence of its own.
        (
            "Frog pallet",
            "A pallet that carries chiller stock only.",
            "A **frog pallet** is a pallet that carries chiller stock only.",
            "A frog pallet is a pallet that carries chiller stock only.",
        ),
        (
            "Blue lane",
            "are the picking aisles next to the loading dock",
            "Orders are picked by wave. **Blue lanes** are the picking aisles "
            "next to the loading dock.",
            "Blue lanes are the picking aisles next to the loading dock",
        ),
        (
            "Net sales value",
            "what a customer pays after discounts.",
            "Net sales value (NSV) is what a customer pays after discounts.",
            "Net sales value (NSV) is what a customer pays after discounts.",
        ),
        (
            "Grodpall",
            "en pall som bara bär kylvaror.",
            "Kylvaror plockas sist; grodpallar är en pall som bara bär kylvaror.",
            "grodpallar är en pall som bara bär kylvaror.",
        ),
        # Whole already: the sentence itself, after a label, a table's cell,
        # an entry whose name stands on the line above.
        (
            "Frog pallet",
            "A **frog pallet** is a pallet that carries chiller stock only.",
            "A **frog pallet** is a pallet that carries chiller stock only.",
            "A frog pallet is a pallet that carries chiller stock only.",
        ),
        (
            "Backorder",
            "An order line that waits for stock.",
            "**Backorder**: An order line that waits for stock.",
            "An order line that waits for stock.",
        ),
        (
            "Days sales outstanding",
            "the average number of days between an invoice and its payment.",
            "DSO Days sales outstanding: the average number of days between an "
            "invoice and its payment.",
            "the average number of days between an invoice and its payment.",
        ),
        (
            "Chiller stock",
            "Products kept between 3 and 4 degrees.",
            "| CH | Chiller stock | Products kept between 3 and 4 degrees. |",
            "Products kept between 3 and 4 degrees.",
        ),
        (
            "Customer",
            "A business that buys products from Wide World Importers.",
            "Customer A business that buys products from Wide World Importers.",
            "A business that buys products from Wide World Importers.",
        ),
        # The entry's label is no part of the definition.
        (
            "Days sales outstanding",
            "Days sales outstanding: the average number of days to payment.",
            "DSO Days sales outstanding: the average number of days to payment.",
            "the average number of days to payment.",
        ),
        (
            "Customer",
            "Customer A business that buys products from Wide World Importers.",
            "Customer A business that buys products from Wide World Importers.",
            "A business that buys products from Wide World Importers.",
        ),
        (
            "Net sales value",
            "Net sales value Net sales value (NSV).",
            "Net sales value Net sales value (NSV).",
            "Net sales value (NSV).",
        ),
        # The sentence does not lead with the name: left as the model gave it.
        (
            "Dock-split",
            "dock-split.",
            "A backorder can be supplier-held, customs-held or dock-split.",
            "dock-split.",
        ),
    ],
)
def test_a_definition_is_its_whole_sentence(name, given, quote, kept) -> None:
    """A Term shows the whole sentence that defines it: a definition given
    as the words after the term's name, "is a pallet that carries chiller
    stock only.", is completed from the start of its sentence in the quote."""
    assert whole(name, given, quote) == kept


def test_a_term_defined_in_prose_keeps_the_whole_sentence() -> None:
    sentence = "A **frog pallet** is a pallet that carries chiller stock only."
    document, passages = wwi("desk.md", f"# Desk\n\n{sentence}\n".encode())
    (section,) = sections(passages)
    answer = GlossaryAnswer.model_validate(
        {
            "terms": [
                {
                    "passage": "P1",
                    "quote": sentence,
                    "name": "Frog pallet",
                    "definition": "is a pallet that carries chiller stock only.",
                    "synonyms": [],
                    "codes": [],
                    "generic": False,
                    "reason": "the desk's own word",
                }
            ],
            "acronyms": [],
            "relations": [],
        }
    )

    (term,) = read_answer(answer, section, (GLOSSARY,)).items.terms

    assert term.definition == (
        "A frog pallet is a pallet that carries chiller stock only."
    )


def test_a_rule_that_quotes_a_step_is_left_to_the_step() -> None:
    from auto_ontology.documents.extract import merged
    from auto_ontology.documents.items import (
        Citation,
        Extraction,
        ProcessItem,
        RuleItem,
        StepItem,
    )

    step = Citation("p", "The order system checks the credit limit.")
    found = merged(
        [
            Extraction(
                processes=[ProcessItem("Ordering", (StepItem(1, "x", step),), step)],
                rules=[
                    RuleItem("The order system checks the credit limit.", step),
                    RuleItem("Cancelled orders carry no revenue.", Citation("q", "y")),
                ],
            )
        ]
    )
    assert [rule.text for rule in found.rules] == ["Cancelled orders carry no revenue."]


def test_a_quote_leaves_out_a_list_items_marker() -> None:
    _, passages = wwi("wwi_order_guide.docx")
    (section,) = sections(passages)
    user = extract.user_message("wwi_order_guide.docx", section)
    label = _quoted(user, "Unit prices are stored")
    answer = GuideAnswer.model_validate(
        {
            "processes": [],
            "rules": [
                {
                    "passage": label,
                    "quote": "- Unit prices are stored in US cents and shown in dollars.",
                    "text": "- Unit prices are stored in US cents and shown in dollars.",
                    "about": [],
                }
            ],
            "relations": [],
        }
    )

    (rule,) = read_answer(answer, section, (GUIDE,)).items.rules

    assert (
        rule.citation.quote
        == rule.text
        == ("Unit prices are stored in US cents and shown in dollars.")
    )


def test_everything_is_written_in_the_documents_own_language() -> None:
    system, _ = prompt((GLOSSARY,))
    assert "in the language of the text and in its own words" in system
    assert "language is null for a synonym in the text's own language" in system
    _, passages = wwi("wwi_glossary.pdf")
    (section,) = sections(passages)
    assert "Language: Swedish (sv)" in extract.user_message("x.pdf", section, "sv")
    assert "Language:" not in extract.user_message("x.pdf", section)
    model = _answers()

    extract_documents([_pending("wwi_glossary.pdf")], wwi_snapshot(), model)

    ((_, _, user),) = model.asked
    assert "Language: English (en)" in user


def test_the_model_reasons_before_it_judges_a_word_generic() -> None:
    system, _ = prompt((GLOSSARY,))
    assert "a reader who works in business or software, but has" in system
    assert "Judge the word, not" in system
    assert "An abbreviation is a synonym, never a" in system
    for kind in (
        "a label of the text's own notation",
        "a value listed inside a sentence",
        "a phrase that describes a column or a quantity",
    ):
        assert kind in system
    fields = list(extract._Term.model_fields)
    assert fields.index("reason") < fields.index("generic")


def test_a_term_a_later_section_defines_takes_that_definition() -> None:
    """A line of translations first, the definition later: the term is
    defined, with the translation among its synonyms."""
    from auto_ontology.documents.extract import merged
    from auto_ontology.documents.items import Citation, Extraction, Synonym, TermItem

    translated = TermItem(
        "Backorder",
        "Restorder.",
        (Synonym("restorder", "sv"),),
        Citation("p1", "| Backorder | restorder |"),
    )
    defined = TermItem(
        "Backorder",
        "An order line that waits for stock.",
        (),
        Citation("p2", "An order line that waits for stock."),
    )

    (term,) = merged(
        [Extraction(terms=[translated]), Extraction(terms=[defined])]
    ).terms

    assert (term.definition, term.citation.passage_id) == (
        "An order line that waits for stock.",
        "p2",
    )
    assert term.synonyms == (Synonym("restorder", "sv"),)


class _Refused(Exception):
    status_code = 400


def test_a_model_that_refuses_temperature_or_seed_is_asked_without_them() -> None:
    """The extraction asks with temperature 0 and a fixed seed, so that the
    wwi handbook read twice gives terms as alike as the model allows. A
    provider that refuses either setting is asked without them, on that
    call and for the rest of the run."""
    from pydantic import BaseModel

    from auto_ontology.documents.extract import LangchainModel

    class Answer(BaseModel):
        text: str

    class Client:
        model_name = "wwi-model"

        def __init__(self, repeatable: bool) -> None:
            self.repeatable = repeatable
            self.asked = 0

        def with_structured_output(self, _schema: Any, **_more: Any) -> Client:
            return self

        def invoke(self, _messages: Any) -> Answer:
            self.asked += 1
            if self.repeatable:
                raise _Refused("Unsupported parameter: 'seed'")
            return Answer(text="Backorder")

    made: list[Client] = []

    def make(repeatable: bool = False) -> Client:
        made.append(Client(repeatable))
        return made[-1]

    model = LangchainModel(make)

    assert model.ask("s", "u", Answer) == Answer(text="Backorder")
    assert model.ask("s", "u", Answer) == Answer(text="Backorder")
    assert [(client.repeatable, client.asked) for client in made] == [
        (True, 1),
        (False, 2),
    ]
    assert (model.usage.calls, model.usage.failed) == (2, 0)


def test_a_failure_that_is_no_refusal_of_a_setting_is_not_asked_again() -> None:
    from pydantic import BaseModel

    from auto_ontology.documents.extract import LangchainModel

    class Answer(BaseModel):
        text: str

    class Client:
        model_name = "wwi-model"
        asked = 0

        def with_structured_output(self, _schema: Any, **_more: Any) -> Client:
            return self

        def invoke(self, _messages: Any) -> Answer:
            Client.asked += 1
            raise _Refused("The response was filtered")

    model = LangchainModel(lambda repeatable=False: Client())

    assert model.ask("s", "u", Answer) is None
    assert (Client.asked, model.usage.failed) == (1, 1)


def test_a_call_whose_every_attempt_gave_no_answer_is_counted_failed(
    monkeypatch,
) -> None:
    from pydantic import BaseModel

    from auto_ontology.documents.extract import LangchainModel
    from auto_ontology.utils import llm_invoke

    class Answer(BaseModel):
        text: str

    monkeypatch.setattr(
        llm_invoke,
        "safe_invoke_with_structured_output",
        lambda client, messages, schema: None,
    )
    model = LangchainModel(lambda repeatable=False: object())

    assert model.ask("s", "u", Answer) is None
    assert (model.usage.calls, model.usage.failed) == (1, 1)
