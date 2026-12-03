# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""What a document may make a Term of: codes, identifiers, abbreviations
and generic words, each refused and counted, and what is kept of them."""

from __future__ import annotations

import re
from typing import Any

import pytest

from auto_ontology.documents import vocabulary
from auto_ontology.documents.extraction import Pending, extract_documents
from auto_ontology.documents.items import (
    AcronymItem,
    Citation,
    Extraction,
    RelationItem,
    Snapshot,
    Synonym,
    SystemTerm,
    TermItem,
)
from auto_ontology.documents.model import document_id
from auto_ontology.documents.tests.support import ROOT, FakeModel, wwi, wwi_snapshot
from auto_ontology.documents.vocabulary import (
    ABBREVIATION,
    CODE,
    GENERIC,
    IDENTIFIER,
    NO_DEFINITION,
    UNDEFINED,
    Ends,
    Identifiers,
)
from auto_ontology.documents.writes import DocumentInfo, build

CITED = Citation("p", "q")


def term(name: str, definition: str = "What it means here.", **more: Any) -> TermItem:
    return TermItem(name, definition, more.pop("synonyms", ()), CITED, **more)


def test_codes_identifiers_and_bare_abbreviations_are_refused_by_code() -> None:
    identifiers = Identifiers(wwi_snapshot(), {"SUPPLIERS"})
    acronyms = [
        AcronymItem("OTIF", "On time in full", CITED),
        AcronymItem("ETA", "Estimated time of arrival", CITED),
    ]
    found = [
        term("D", "Delivered."),
        term("Delivered", "Every line received.", codes=("D", "DEL")),
        term("DEL", "Delivered."),
        term("Sales_orders", "The table of orders."),
        term("Sales_order_lines.quantity", "Units ordered."),
        term("SUPPLIERS", "The table of suppliers."),
        term("OTIF", "On time in full: orders delivered whole on the day promised."),
        term("ETA", "Estimated time of arrival."),
        term("MOQ", "Minimum order quantity."),
        term("Buying group", "A group of customers with one price list."),
    ]

    kept, refused, names, _ = vocabulary.screen(found, acronyms, identifiers)

    assert [(t.name, [s.text for s in t.synonyms]) for t in kept] == [
        ("Delivered", []),
        ("On time in full", ["OTIF"]),
        ("Buying group", []),
    ]
    assert kept[0].codes == ("D", "DEL")
    assert dict(refused.counts) == {CODE: 2, IDENTIFIER: 3, ABBREVIATION: 2}
    assert refused.examples[ABBREVIATION] == ["ETA", "MOQ"]
    assert {"d", "del", "supplier", "eta", "moq"} <= names


def test_a_name_that_holds_an_identifier_is_an_identifier() -> None:
    """ "Amounts in `unit_price`" names columns, not a thing: a name with text
    in backticks, a word with an underscore or table.column of names the
    system has is the dictionary's business. A dotted name the system does
    not know, a version or a product, is judged as a word."""
    identifiers = Identifiers(wwi_snapshot())
    found = [
        term("Amounts in `unit_price` and `credit_limit`", "are US cents."),
        term("Quantities with _cases", "are counted in cases."),
        term("Open in orders.status", "is an order not yet picked."),
        term("Dates in sales_orders.order_date", "are in the warehouse's zone."),
        term("Order desk 2.1 release", "The second version of the order system."),
        term("Frog floor", "The stock below which chiller stock is ordered again."),
    ]

    kept, refused, *_ = vocabulary.screen(found, [], identifiers)

    assert [t.name for t in kept] == ["Order desk 2.1 release", "Frog floor"]
    assert dict(refused.counts) == {IDENTIFIER: 4}


def test_a_term_cited_by_a_sentence_about_a_column_is_an_identifier() -> None:
    """A sentence that leads with a column describes the column: the
    phrase it gives the column is no Term. A sentence that only mentions a
    column, or leads with a code, defines its term."""
    identifiers = Identifiers(wwi_snapshot())

    def cited(name: str, quote: str) -> TermItem:
        return TermItem(name, "What it means here.", (), Citation("p", quote))

    found = [
        cited(
            "Agreed credit ceiling",
            "`sales_customers.credit_limit` is the **agreed credit ceiling** of "
            "a customer.",
        ),
        cited("List price", "- unit_price: the **list price** of one unit."),
        cited("Day of order", "`order_date` is the day of order."),
        cited(
            "Frog floor",
            "**Frog floor**: The stock on hand, `stock_on_hand`, below which "
            "chiller stock is ordered again.",
        ),
        cited("Damaged in transit", "`DM` = Damaged in transit, as the carrier says."),
    ]

    kept, refused, *_ = vocabulary.screen(found, [], identifiers)

    assert [t.name for t in kept] == ["Frog floor", "Damaged in transit"]
    assert refused.examples == {
        IDENTIFIER: ["Agreed credit ceiling", "List price", "Day of order"]
    }


def test_a_code_that_is_an_identifier_or_the_terms_abbreviation_is_no_code() -> None:
    """The model lists a column's name or a term's abbreviation among its
    codes: neither is a value of a list of codes."""
    identifiers = Identifiers(wwi_snapshot())
    acronyms = [AcronymItem("DSO", "Days sales outstanding", CITED)]
    bracketed = Citation("p", "The frog floor (FFL) is the stock we reorder at.")
    found = [
        TermItem(
            "Frog floor",
            "The stock we reorder at.",
            (),
            bracketed,
            codes=("stock_on_hand", "FFL"),
        ),
        term("Days sales outstanding", "Days to payment.", codes=("DSO",)),
        term("Cold stock", "Kept cold.", synonyms=(Synonym("CST"),), codes=("CST",)),
        term("Chiller stock", "Products kept cold.", codes=("CH", "quantity")),
        # A row of a code list keeps the code written after its label.
        TermItem(
            "Courier", "Courier (CO)", (), Citation("p", "Courier (CO)"), codes=("CO",)
        ),
    ]

    kept, _, _, rows = vocabulary.screen(found, acronyms, identifiers)

    assert [(t.name, t.codes) for t in kept] == [
        ("Frog floor", ()),
        ("Days sales outstanding", ()),
        ("Cold stock", ()),
        ("Chiller stock", ("CH",)),
    ]
    assert [(t.name, t.codes) for t in rows] == [("Courier", ("CO",))]


def test_capitals_the_system_has_no_table_for_are_an_abbreviation() -> None:
    kept, refused, *_ = vocabulary.screen(
        [term("WHSE", "The table of warehouses.")], [], Identifiers(Snapshot())
    )
    assert kept == [] and dict(refused.counts) == {ABBREVIATION: 1}


def test_a_generic_word_is_kept_only_as_a_term_the_system_or_run_has() -> None:
    snapshot = Snapshot(
        terms=(SystemTerm("t-customer", "Customer"),),
        stated=(SystemTerm("t-wave", "Pick wave", synonyms=("Plockvåg",)),),
    )
    found = [
        term("Customer", generic=True, match="t-customer"),
        term("Invoice", generic=True),
        term("Plockvåg", generic=True),
        term("Buying group"),
        term("Group", generic=True, synonyms=(Synonym("Buying group"),)),
    ]
    ends = Ends.of(snapshot, found)

    kept, refused, names = vocabulary.settle(found, ends)

    assert [(t.name, t.match) for t in kept] == [
        ("Customer", "t-customer"),
        ("Pick wave", None),
        ("Buying group", None),
        ("Buying group", None),
    ]
    assert dict(refused.counts) == {GENERIC: 1} and names == {"invoice"}


@pytest.mark.parametrize("glossary_first", [True, False])
def test_a_synonym_two_matched_terms_share_is_no_relation_end(
    glossary_first: bool,
) -> None:
    """The glossary's Sales order and the handbook's Customer, each matched
    to the system's Term, both list note; the order guide names note only as
    the end of a relation, which is no Term, in either order of the run."""
    snapshot = Snapshot(
        terms=(
            SystemTerm("t-order", "Sales Order"),
            SystemTerm("t-customer", "Customer"),
            SystemTerm("t-product", "Product"),
        )
    )
    order = term("Sales order", match="t-order", synonyms=(Synonym("note"),))
    customer = term("Customer", match="t-customer", synonyms=(Synonym("note"),))
    found = [order, customer] if glossary_first else [customer, order]
    guide = Extraction(
        relations=[RelationItem("RELATED_TO", "Note", "Product", CITED, "lists")]
    )
    info = DocumentInfo("d" * 32, f"{ROOT}/wwi_order_guide.docx", "g", ("guide",), "h")

    ends = Ends.of(snapshot, found)
    kept, refused = vocabulary.relations(
        guide.relations, [], Identifiers(snapshot), ends, set()
    )

    assert not ends.known("note")
    assert kept == []
    assert dict(refused.counts) == {f"relation: {UNDEFINED}": 1}
    assert build(info, guide, snapshot, ends).links == []


def test_a_relation_needs_two_ends_that_are_terms() -> None:
    """A relation made a Term of each end no rule refused: an end that is
    only named, Pick list, Shipment, or that a term without a definition
    names, Dispatch note, is no Term, and the relation goes with it."""
    snapshot = Snapshot(
        terms=(SystemTerm("t-customer", "Customer"),),
        stated=(SystemTerm("t-wave", "Pick wave", "Orders picked together."),),
    )
    ends = Ends.of(
        snapshot,
        [
            term("Buying group"),
            term("Kund", match="t-customer"),
            term("Dispatch note", ""),
        ],
    )
    acronyms = [AcronymItem("DSO", "Days sales outstanding", CITED)]

    def related(source: str, target: str, *generic: str) -> RelationItem:
        return RelationItem("PART_OF", source, target, CITED, generic_ends=generic)

    kept, refused = vocabulary.relations(
        [
            related("Kund", "Buying group"),
            related("Pick wave", "Customer"),
            related("Corporate customer", "Customer", "Corporate customer"),
            related("Pick list", "Shipment"),
            related("Dispatch note", "Customer"),
            related("Credit limit", "Customer"),
            related("D", "Customer"),
            related("sales_orders", "Customer"),
            related("DSO", "Customer"),
            related("KPI", "Customer"),
        ],
        acronyms,
        Identifiers(snapshot),
        ends,
        {"credit limit"},
    )

    assert [(r.source, r.target) for r in kept] == [
        ("Kund", "Buying group"),
        ("Pick wave", "Customer"),
    ]
    assert dict(refused.counts) == {
        f"relation: {GENERIC}": 1,
        f"relation: {vocabulary.UNDEFINED}": 3,
        f"relation: {vocabulary.REFUSED_TERM}": 1,
        f"relation: {CODE}": 1,
        f"relation: {IDENTIFIER}": 1,
        f"relation: {ABBREVIATION}": 1,
    }
    assert refused.examples[f"relation: {vocabulary.UNDEFINED}"] == [
        "Pick list PART_OF Shipment",
        "Dispatch note PART_OF Customer",
        "DSO PART_OF Customer",
    ]


# A glossary written for the rules: a code list, a table named in prose, an
# abbreviation with and without a definition, generic words the system has
# and has not, and a term of the organisation's own with its code.
GLOSSARY = """\
# Order desk glossary

## Terms

- **Customer**: A business that buys from us.
- **Invoice**: A request for payment for goods delivered.
- **Buying group**: A group of customers that agrees one price list.
- **OTIF**: On time in full: the share of orders delivered whole on the day promised.
- **ETA**: Estimated time of arrival.
- **SALES_ORDERS**: The table that holds one row per order.

## Stock classes

| Code | Class | Description |
|---|---|---|
| CH | Chiller stock | Products kept between 3 and 4 degrees. |
| D | Dry goods | Products kept at room temperature. |

## Acronyms

- OTIF: On time in full.
- ETA: Estimated time of arrival.

## How the terms relate

A customer is part of a buying group. A corporate customer is a kind of customer.
"""


def _answer(user: str) -> dict[str, Any]:
    found = re.split(r"^\[(P\d+)\][^\n]*\n", user, flags=re.M)
    texts = {found[i]: found[i + 1] for i in range(1, len(found), 2)}

    def at(quote: str) -> str:
        return next(label for label, text in texts.items() if quote in text)

    def item(quote: str, **values: Any) -> dict[str, Any]:
        return {"passage": at(quote), "quote": quote, **values}

    def defined(name: str, quote: str, generic: bool, codes=()) -> dict[str, Any]:
        return item(
            quote,
            name=name,
            definition=quote,
            synonyms=[],
            codes=list(codes),
            generic=generic,
            reason="why",
        )

    return {
        "terms": [
            defined("Customer", "A business that buys from us.", True),
            defined("Invoice", "A request for payment for goods delivered.", True),
            defined(
                "Buying group",
                "A group of customers that agrees one price list.",
                False,
            ),
            defined(
                "OTIF",
                "On time in full: the share of orders delivered whole on the day promised.",
                False,
            ),
            defined("ETA", "Estimated time of arrival.", False),
            defined("SALES_ORDERS", "The table that holds one row per order.", False),
            defined(
                "Chiller stock", "Products kept between 3 and 4 degrees.", False, ["CH"]
            ),
            defined("D", "Products kept at room temperature.", False),
        ],
        "acronyms": [
            item(
                "OTIF: On time in full.",
                name="OTIF",
                expansion="On time in full",
            ),
            item(
                "ETA: Estimated time of arrival.",
                name="ETA",
                expansion="Estimated time of arrival",
            ),
        ],
        "relations": [
            item(
                "A customer is part of a buying group.",
                kind="PART_OF",
                source="Customer",
                target="Buying group",
                name=None,
                cardinality=None,
                generic_ends=["Customer"],
            ),
            item(
                "A corporate customer is a kind of customer.",
                kind="IS_A",
                source="Corporate customer",
                target="Customer",
                name=None,
                cardinality=None,
                generic_ends=["Corporate customer", "Customer"],
            ),
        ],
    }


def test_a_glossary_makes_terms_of_its_own_vocabulary_only() -> None:
    document, passages = wwi("desk.md", GLOSSARY.encode())
    pending = Pending(
        DocumentInfo(
            document_id(f"{ROOT}/desk.md"),
            f"{ROOT}/desk.md",
            "desk.md",
            ("glossary",),
            "h",
        ),
        document,
        tuple(passages),
    )
    snapshot = wwi_snapshot(terms=(SystemTerm("t-customer", "Customer", "Generated."),))
    model = FakeModel({"GlossaryAnswer": lambda system, user: _answer(user)})

    (write,), report = extract_documents([pending], snapshot, model)

    own = {n.values["name"]: n.values for n in write.nodes if n.label == "Term"}
    assert set(own) == {
        "Buying group",
        "On time in full",
        "Chiller stock",
    }
    assert own["Chiller stock"]["codes"] == ["CH"]
    assert own["On time in full"]["synonyms"] == ["OTIF"]
    (addition,) = [a for a in write.additions if a.label == "Term"]
    assert (addition.node_id, addition.text) == (
        "t-customer",
        "A business that buys from us.",
    )
    assert dict(report.refused) == {
        GENERIC: 1,
        ABBREVIATION: 1,
        IDENTIFIER: 1,
        CODE: 1,
        f"relation: {GENERIC}": 1,
    }
    assert report.refused_examples[GENERIC] == ["Invoice"]
    links = {(link.kind, link.source[1], link.target[1]) for link in write.links}
    assert links == {("PART_OF", "t-customer", own_id("Buying group"))}
    acronyms = {n.values["name"] for n in write.nodes if n.label == "Acronym"}
    assert acronyms == {"OTIF", "ETA"}


def own_id(name: str) -> str:
    from auto_ontology.documents.items import term_id

    return term_id(name)


def test_a_term_matched_under_another_name_keeps_that_name_and_its_relations() -> None:
    from auto_ontology.documents.items import Extraction
    from auto_ontology.documents.writes import build

    snapshot = Snapshot(terms=(SystemTerm("t-customer", "Customer"),))
    extraction = Extraction(
        terms=[
            term("Kund", match="t-customer", synonyms=(Synonym("customer", "en"),)),
            term("Inköpsgrupp"),
        ],
        relations=[
            RelationItem("PART_OF", "Kund", "Inköpsgrupp", CITED),
            RelationItem("PART_OF", "Kund", "Kundklubb", CITED),
        ],
    )

    write = build(
        DocumentInfo("d", "d.md", "d.md", ("glossary",), "h"), extraction, snapshot
    )

    (addition,) = write.additions
    assert [s.text for s in addition.synonyms] == ["Kund", "customer"]
    (link,) = write.links
    assert link.source == ("Term", "t-customer")
    # Kundklubb is only named: the relation is left out and makes no Term.
    assert {n.values["name"] for n in write.nodes} == {"Inköpsgrupp"}


def test_a_swedish_glossary_and_guide_are_kept_in_swedish() -> None:
    from auto_ontology.documents.tests.support import (
        expected_sv,
        oracle_model,
        wwi_terms,
    )

    labels = expected_sv()
    pending = []
    for name, labelled in labels.items():
        document, passages = wwi(name)
        path = f"{ROOT}/{name}"
        info = DocumentInfo(
            document_id(path), path, name, tuple(labelled["kinds"]), "h"
        )
        pending.append(Pending(info, document, tuple(passages)))
    model = oracle_model()

    (glossary, guide), report = extract_documents(
        pending, wwi_snapshot(terms=wwi_terms()), model
    )

    users = [user for _, _, user in model.asked]
    assert all("Language: Swedish (sv)" in user for user in users)
    own = {n.values["name"]: n.values for n in glossary.nodes if n.label == "Term"}
    # Orderrad is a generic word that only meaning, not asked here, matches.
    assert set(own) == {
        "Inköpsgrupp",
        "Kylvara",
        "Kundkredittid",
        "Plockvåg",
        "Grodpall",
    }
    assert own["Kylvara"]["description"].startswith("En produkt som måste")
    assert own["Inköpsgrupp"]["synonym_languages"] == {"buying group": "en"}
    assert own["Kundkredittid"]["synonyms"][0] == "DSO"
    added = {a.node_id: a for a in glossary.additions if a.label == "Term"}
    assert set(added) == {"t-customer", "t-sales-order", "t-product"}
    assert added["t-customer"].synonyms[0].text == "Kund"
    assert {"Kreditgräns", "Användare", "Orderrad", "Orderdatum"} <= set(
        report.refused_examples[GENERIC]
    )
    # Restorder's definition is its English word only.
    assert report.refused_examples[NO_DEFINITION] == ["Restorder"]
    steps = [n.values["text"] for n in guide.nodes if n.label == "Step"]
    assert "Ekonomiassistenten utfärdar en kreditnota i ekonomisystemet." in steps
    held = [link for link in guide.links if link.kind == "RELATED_TO"]
    assert [link.values["name"] for link in held] == ["rymmer"]
    # Lastkajstid is only named: no Term, and no relation to it.
    assert report.refused_examples[f"relation: {vocabulary.UNDEFINED}"] == [
        "Plockvåg PART_OF Lastkajstid"
    ]


def test_the_english_set_makes_terms_as_the_labels_say() -> None:
    """The labelled cases of each rule, read by a model that answers as
    the labels do: a generic word a Term has as a synonym, generic words
    whose nearest Term is another thing, a definition that is a translation,
    rows of code lists that say no more than their labels, with and without
    a Term the list belongs to and written as code = label, rows that name
    the system's columns, by a table's name or by the source name its
    dictionary heading gives, a word of the organisation's own that a Term
    has as a synonym, and a relation with an end no document defines."""
    from auto_ontology.documents.tests.support import (
        expected,
        oracle_model,
        wwi_terms,
    )

    labels = expected()
    pending = []
    for name, labelled in labels.items():
        document, passages = wwi(name)
        path = f"{ROOT}/{name}"
        info = DocumentInfo(
            document_id(path), path, name, tuple(labelled["kinds"]), "h"
        )
        pending.append(Pending(info, document, tuple(passages)))

    writes, report = extract_documents(
        pending, wwi_snapshot(terms=wwi_terms()), oracle_model()
    )

    by_name = {write.document.name: write for write in writes}
    glossary, codes = by_name["wwi_glossary.pdf"], by_name["wwi_codes.xlsx"]
    to_order = [a for a in glossary.additions if a.node_id == "t-sales-order"]
    assert {(a.text, a.matched_by) for a in to_order} == {
        (
            "A customer's request for one or more products on one date, taken by "
            "a salesperson.",
            "name",
        ),
        ("The order desk's short name for a sales order.", "synonym"),
    }
    assert len({a.id for a in to_order}) == 2
    terms = {n.values["name"]: n.values for n in codes.nodes if n.label == "Term"}
    assert terms["Buying group"]["codes"] == ["TT", "WT"]
    assert not {"Tailspin Toys", "Courier", "Order amounts"} & set(terms)
    described = {(a.node_id, a.text) for a in codes.additions if a.label == "Column"}
    assert (
        "sales_orders.order_date",
        "Order dates: In the warehouse's time zone.",
    ) in (described)
    assert {"Order date", "Unit price"} <= set(report.refused_examples[GENERIC])
    assert report.refused_examples[NO_DEFINITION] == [
        "Dispatch note",
        "Net sales value",
    ]
    assert {"Tailspin Toys", "Wingtip Toys", "Courier", "Pickup", "Post"} <= set(
        report.refused_examples[CODE]
    )
    handbook = by_name["wwi_handbook.md"]
    own = {n.values["name"] for n in handbook.nodes if n.label == "Term"}
    described = {
        n.values["name"]: n.values["description"]
        for n in handbook.nodes
        if n.label == "Term"
    }
    assert described["Blue lane"] == (
        "Blue lanes are the picking aisles next to the loading dock."
    )
    assert not {"Damaged in transit", "Wrong item sent", "Shelf value"} & own
    assert {"Damaged in transit", "Wrong item sent"} <= set(
        report.refused_examples[CODE]
    )
    assert report.refused_examples[IDENTIFIER][-2:] == [
        "Amounts in `unit_price` and `credit_limit`",
        "Agreed credit ceiling",
    ]
    assert not {"Desk-checked", "Name-guessed", "Dock-split", "Quantity"} & own
    (stock_item,) = [a for a in glossary.additions if a.node_id == "t-product"][1:]
    assert (stock_item.matched_by, [s.text for s in stock_item.synonyms]) == (
        "synonym",
        ["Stock item"],
    )
    made = {n.values["name"]: n.id for n in glossary.nodes if n.label == "Term"}
    kinds = {(k.kind, k.source[1], k.target[1]) for k in glossary.links}
    assert ("IS_A", made["Frog run"], "t-sales-order") in kinds
    assert "Dock slot" not in made
    assert report.refused_examples[f"relation: {vocabulary.UNDEFINED}"] == [
        "Frog run PART_OF Dock slot"
    ]


def test_a_term_named_by_an_acronyms_expansion_carries_the_abbreviation() -> None:
    acronyms = [
        AcronymItem("DSO", "Kundkredittid", CITED),
        AcronymItem("EAN", "European Article Number", CITED),
    ]

    kept, refused, *_ = vocabulary.screen(
        [
            term("Kundkredittid", "Det genomsnittliga antalet dagar till betalning."),
            term("European Article Number", "European Article Number."),
        ],
        acronyms,
        Identifiers(Snapshot()),
    )

    assert [(t.name, [s.text for s in t.synonyms]) for t in kept] == [
        ("Kundkredittid", ["DSO"])
    ]
    assert refused.examples == {ABBREVIATION: ["European Article Number"]}


def test_a_definition_that_says_only_a_name_or_a_translation_is_none() -> None:
    """A definition that is only another name or a translation, as
    "Följesedel." is of Dispatch note, is none: the term is kept only as the
    Term it names, to which it adds its synonyms."""
    from auto_ontology.documents.items import Extraction
    from auto_ontology.documents.matching import match_terms
    from auto_ontology.documents.writes import build

    snapshot = Snapshot(terms=(SystemTerm("t-order", "Sales Order"),))
    found = [
        term("Dispatch note", "Följesedel.", synonyms=(Synonym("följesedel", "sv"),)),
        term(
            "Sales order",
            "Försäljningsorder",
            synonyms=(Synonym("order"), Synonym("försäljningsorder", "sv")),
        ),
        term("Pick wave", "plockvåg", synonyms=(Synonym("plockvåg", "sv"),)),
        term("Order line", "Order line / line item.", synonyms=(Synonym("line item"),)),
    ]

    kept, refused, *_ = vocabulary.screen(found, [], Identifiers(Snapshot()))
    matched, _ = match_terms(kept, snapshot.terms)
    elsewhere = term("Pick wave", "A batch of sales orders picked together.")
    settled, refusals, names = vocabulary.settle(
        matched, Ends.of(snapshot, [*matched, elsewhere])
    )

    assert not refused.counts and {t.definition for t in kept} == {""}
    assert [(t.name, t.match) for t in settled] == [
        ("Sales order", "t-order"),
        ("Pick wave", None),
    ]
    assert dict(refusals.counts) == {NO_DEFINITION: 2} and names == set()
    write = build(
        DocumentInfo("d", "d.md", "d.md", ("glossary",), "h"),
        Extraction(terms=settled),
        snapshot,
    )
    (addition,) = write.additions
    assert addition.text is None and [s.text for s in addition.synonyms] == [
        "order",
        "försäljningsorder",
    ]


def test_a_code_list_row_that_says_only_its_label_is_a_code_of_the_lists_term() -> None:
    """A row of a code list whose description repeats its label is no
    Term: its code goes to the Term the list's heading names, and is left
    out when the heading names none."""
    from auto_ontology.documents.items import Citation, Extraction
    from auto_ontology.documents.writes import build

    groups = Citation("p1", "| TT | Tailspin Toys | Tailspin Toys |")
    methods = Citation("p2", "| CO | Courier |")
    kinds = Citation("p3", "| SM | Supermarket |")
    found = [
        TermItem("Tailspin Toys", "Tailspin Toys", (), groups, codes=("TT",)),
        TermItem("Wingtip Toys", "Wingtip Toys.", (), groups, codes=("WT",)),
        TermItem("Courier", "Courier", (), methods, codes=("CO",)),
        TermItem("Supermarket", "Supermarket", (), kinds, codes=("SM",)),
    ]
    snapshot = Snapshot(terms=(SystemTerm("t-category", "Customer category"),))

    kept, refused, names, coded = vocabulary.screen(found, [], Identifiers(snapshot))
    owners = vocabulary.owned(
        [],
        coded,
        {"p1": "Buying group", "p2": "Delivery method", "p3": "2. Customer category"},
        Ends.of(snapshot, [term("Buying group", "A group of customers.")]),
    )

    assert kept == [] and dict(refused.counts) == {CODE: 4}
    assert [(t.name, t.match, t.codes, t.definition) for t in owners] == [
        ("Buying group", None, ("TT", "WT"), ""),
        ("Customer category", "t-category", ("SM",), ""),
    ]
    write = build(
        DocumentInfo("d", "d.md", "d.md", ("glossary",), "h"),
        Extraction(terms=owners),
        snapshot,
    )
    (node,) = write.nodes
    assert (node.values["description"], node.values["codes"]) == (None, ["TT", "WT"])
    (addition,) = write.additions
    assert (addition.text, addition.codes) == (None, ("SM",))


def test_rows_of_a_code_list_defined_by_its_sentence_are_codes() -> None:
    """A definition several terms with codes share is none of theirs: the
    rows of the wwi return reasons, each given the sentence that introduces
    their list, are codes."""
    reasons = "The reason a customer service agent records for a return."
    found = [
        term("Damaged in transit", reasons, codes=("DM",)),
        term("Wrong item sent", reasons, codes=("WI",)),
        term("Chiller stock", "Products kept between 3 and 4 degrees.", codes=("CH",)),
        term("Return", reasons),
    ]

    kept, refused, _, coded = vocabulary.screen(found, [], Identifiers(Snapshot()))

    assert [t.name for t in kept] == ["Chiller stock", "Return"]
    assert dict(refused.counts) == {CODE: 2}
    assert [t.codes for t in coded] == [("DM",), ("WI",)]


CODE_LISTS = """# Order desk lists

## Terms

- **Buying group**: A group of customers that agrees one price list.

## Buying group

| Code | Name | Description |
|---|---|---|
| TT | Tailspin Toys | Tailspin Toys |
| WT | Wingtip Toys | Wingtip Toys |
"""


def test_a_code_list_under_a_terms_heading_gives_that_term_its_codes() -> None:
    def answer(system: str, user: str) -> dict[str, Any]:
        texts = dict(
            re.findall(r"^\[(P\d+)\][^\n]*\n(.*?)(?=^\[P|\Z)", user, re.M | re.S)
        )

        def at(quote: str) -> str:
            return next(label for label, text in texts.items() if quote in text)

        def row(code: str, name: str) -> dict[str, Any]:
            quote = f"| {code} | {name} | {name} |"
            return {
                "passage": at(quote),
                "quote": quote,
                "name": name,
                "definition": name,
                "synonyms": [],
                "codes": [code],
                "generic": False,
                "reason": "why",
            }

        defined = "A group of customers that agrees one price list."
        return {
            "terms": [
                {
                    "passage": at(defined),
                    "quote": defined,
                    "name": "Buying group",
                    "definition": defined,
                    "synonyms": [],
                    "codes": [],
                    "generic": False,
                    "reason": "why",
                },
                row("TT", "Tailspin Toys"),
                row("WT", "Wingtip Toys"),
            ],
            "acronyms": [],
            "relations": [],
        }

    document, passages = wwi("lists.md", CODE_LISTS.encode())
    pending = Pending(
        DocumentInfo(
            document_id(f"{ROOT}/lists.md"),
            f"{ROOT}/lists.md",
            "lists.md",
            ("glossary",),
            "h",
        ),
        document,
        tuple(passages),
    )

    (write,), report = extract_documents(
        [pending], wwi_snapshot(), FakeModel({"GlossaryAnswer": answer})
    )

    terms = [n.values for n in write.nodes if n.label == "Term"]
    assert [(t["name"], t.get("codes")) for t in terms] == [
        ("Buying group", ["TT", "WT"])
    ]
    assert terms[0]["description"] == "A group of customers that agrees one price list."
    assert report.refused == {CODE: 2}


def test_a_term_near_a_term_in_meaning_stays_only_if_it_names_it() -> None:
    """A nearby meaning alone put other things' definitions on a Term: a
    label of a table's columns, a property of the thing. A generic word
    matched so is left to be refused, any other term is a Term of its own."""
    system = (
        SystemTerm("t-order", "Sales Order", synonyms=("Order",)),
        SystemTerm("t-line", "Sales Order Line"),
        SystemTerm("t-product", "Product"),
    )
    found = [
        term("Order line", generic=True, match="t-line", matched_by="meaning"),
        term(
            "Orderrad",
            generic=True,
            match="t-line",
            matched_by="meaning",
            synonyms=(Synonym("order line", "en"),),
        ),
        term("Order date", generic=True, match="t-order", matched_by="meaning"),
        term("Unit price", generic=True, match="t-product", matched_by="meaning"),
        term("Order", generic=True, match="t-order", matched_by="synonym"),
        term("Pick wave", match="t-order", matched_by="meaning"),
        term("Order dates", match="t-order", matched_by="meaning"),
        term("Product line", match="t-product", matched_by="meaning"),
        term("Line", match="t-line", matched_by="meaning"),
    ]

    kept = vocabulary.by_meaning(found, system)

    assert [(t.name, t.match) for t in kept] == [
        ("Order line", "t-line"),
        ("Orderrad", "t-line"),
        ("Order date", None),
        ("Unit price", None),
        ("Order", "t-order"),
        ("Pick wave", None),
        ("Order dates", None),
        ("Product line", None),
        ("Line", "t-line"),
    ]
    assert vocabulary.content_words("The orders of the day") == {"order", "day"}


def test_a_code_row_a_translation_or_an_abbreviation_is_no_definition() -> None:
    """A code list's row read as `` `CO` = Courier ``, a line of
    translations whose definition is the synonym it lists, a/b/c, and a
    name repeated with its abbreviation in brackets say no more than the
    name."""
    from auto_ontology.documents.items import defined

    assert not defined(term("Courier", "`CO` = Courier", codes=("CO",)))
    assert not defined(term("Courier", "CO = Courier.", codes=("CO",)))
    assert not defined(
        term(
            "Dispatch note",
            "följesedel/fraktsedel",
            synonyms=(Synonym("följesedel/fraktsedel", "sv"),),
        )
    )
    assert defined(
        term("Courier", "`CO` = a courier firm picks the goods up.", codes=("CO",))
    )
    assert not defined(term("Net sales value", "Net sales value (NSV)."))
    assert defined(term("Net sales value", "Sales after discounts (NSV)."))


def test_a_sentence_that_lists_terms_defines_none_of_them() -> None:
    listed = "In Swedish a pick wave is plockvåg and backorders are restorder."
    both = "A pallet that carries chiller stock only."
    found = [
        term("Pick wave", listed),
        term("Backorder", listed),
        term("Frog pallet", both),
        term("Green pallet", both),
        term("Blue lane", "The blue lane is the dock lane for chiller stock."),
    ]

    kept, *_ = vocabulary.screen(found, [], Identifiers(wwi_snapshot()))

    assert {t.name: t.definition for t in kept} == {
        "Pick wave": "",
        "Backorder": "",
        "Frog pallet": both,
        "Green pallet": both,
        "Blue lane": "The blue lane is the dock lane for chiller stock.",
    }


def test_a_generic_word_the_model_confirms_by_meaning_alone_is_refused() -> None:
    document, passages = wwi(
        "desk.md", b"# Desk\n\n- **Order date**: The day of an order.\n"
    )
    quote = "The day of an order."

    def answer(system: str, user: str) -> dict[str, Any]:
        label = re.search(r"^\[(P\d+)\]", user, re.M)[1]
        return {
            "terms": [
                {
                    "passage": label,
                    "quote": quote,
                    "name": "Order date",
                    "definition": quote,
                    "synonyms": [],
                    "codes": [],
                    "generic": True,
                    "reason": "an everyday word",
                }
            ],
            "acronyms": [],
            "relations": [],
        }

    model = FakeModel(
        {
            "GlossaryAnswer": answer,
            "_Choices": lambda system, user: {"choices": [{"term": 1, "same_as": 1}]},
        }
    )
    pending = Pending(
        DocumentInfo(
            document_id(f"{ROOT}/desk.md"),
            f"{ROOT}/desk.md",
            "desk.md",
            ("glossary",),
            "h",
        ),
        document,
        tuple(passages),
    )
    snapshot = wwi_snapshot(terms=(SystemTerm("t-order", "Sales Order"),))

    (write,), report = extract_documents(
        [pending], snapshot, model, nearest=lambda text: [("t-order", 0.9)]
    )

    assert (write.nodes, write.additions) == ([], [])
    assert report.matched == {"new": 1} and report.refused == {GENERIC: 1}
