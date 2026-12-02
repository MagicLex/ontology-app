# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The data dictionary read by its structure, on the wwi handbook."""

from __future__ import annotations

from dataclasses import replace

import pytest

from auto_ontology.documents.dictionary import (
    DictionaryReader,
    HeaderRoles,
    cell_name,
    plain_roles,
)
from auto_ontology.documents.items import CatalogColumn, CatalogTable
from auto_ontology.documents.quotes import normalised
from auto_ontology.documents.tests.support import expected, wwi, wwi_snapshot

HANDBOOK = expected()["wwi_handbook.md"]


def test_the_handbook_dictionary_describes_every_table_and_column() -> None:
    document, passages = wwi("wwi_handbook.md")
    asked: list[tuple[str, ...]] = []
    reader = DictionaryReader(wwi_snapshot(), lambda header, rows: asked.append(header))

    result = reader.read(document, passages)

    found = {
        (item.table, item.column): (item.text, item.citation.quote)
        for item in result.items.descriptions
    }
    labelled = {
        (row["table"], row["column"]): (row["description"], row["quote"])
        for row in HANDBOOK["columns"]
    } | {
        (row["table"], None): (row["description"], row["quote"])
        for row in HANDBOOK["tables"]
    }
    assert found == labelled
    assert (result.tables, result.columns) == (4, 21)
    assert (result.unmatched, dict(result.dropped), asked, reader.calls) == (
        [],
        {},
        [],
        0,
    )
    texts = {p.passage_id: p.text for p in passages}
    for item in result.items.descriptions:
        assert normalised(item.citation.quote) in normalised(
            texts[item.citation.passage_id]
        )


def test_the_dictionary_passages_are_not_the_models() -> None:
    document, passages = wwi("wwi_handbook.md")

    result = DictionaryReader(wwi_snapshot()).read(document, passages)

    dictionary = {
        p.heading.split(" > ")[-1] for p in passages if p.passage_id in result.passages
    }
    # The figures name columns as STOCK_ITEMS.column, the source name the
    # heading of the products' section gives beside sales_products.
    assert dictionary == {
        *(row["where"]["heading"][-1] for row in HANDBOOK["tables"]),
        "4. Report figures",
    }
    assert "STOCK_ITEMS - sales_products" in dictionary
    assert not any(
        "Glossary" in p.heading for p in passages if p.passage_id in result.passages
    )


def test_an_entry_the_system_does_not_have_is_unmatched_and_makes_nothing() -> None:
    document, passages = wwi("wwi_handbook.md")
    snapshot = wwi_snapshot()
    without = replace(
        snapshot,
        tables=tuple(
            replace(table, columns=table.columns[:-1])
            for table in snapshot.tables
            if table.name != "sales_products"
        ),
    )

    result = DictionaryReader(without).read(document, passages)

    assert sorted(result.unmatched) == [
        "STOCK_ITEMS - sales_products",
        "sales_customers.account_opened",
        "sales_order_lines.unit_price",
        "sales_orders.status",
    ]
    assert result.tables == 3
    assert result.columns == 21 - 5 - 3
    assert "sales_products" not in {item.table for item in result.items.descriptions}


@pytest.mark.parametrize(
    "header, roles",
    [
        (("Column", "Description"), HeaderRoles(0, 1)),
        (("column", "type", "key", "description", "evidence"), HeaderRoles(0, 3)),
        (("Kolumn", "Datatyp", "Beskrivning"), HeaderRoles(0, 2)),
        (("Fältnamn", "Betydelse"), HeaderRoles(0, 1)),
        (("Tabell", "Kolumn", "Beskrivning"), HeaderRoles(1, 2, 0)),
        (("Name", "Column", "Meaning"), HeaderRoles(1, 2)),
        (("**Field**", "`Comment`"), HeaderRoles(0, 1)),
        (("Kod", "Text"), None),
        (("Column", "Type"), None),
    ],
)
def test_a_plain_header_settles_the_roles(header, roles) -> None:
    assert plain_roles(header) == roles


def test_a_cell_names_its_column_without_markup() -> None:
    assert cell_name("`order_id` (PK)") == "order_id"
    assert cell_name("**ORDER_ID**") == "ORDER_ID"
    assert cell_name("  ") is None


SWEDISH = b"""# Datakatalog

## sales_orders

En rad per order.

| Kolumn | Datatyp | Beskrivning |
|---|---|---|
| order_id | int | Orderns nummer. |
| order_date | date | Dagen ordern togs. |

- (customer_id) -> sales_customers (customer_id)
- (order_id) \xe2\x86\x92 `sales_order_lines` (order_id). Stated by the source.
"""


def test_a_swedish_section_is_read_and_its_join_is_a_rule_about_both() -> None:
    document, passages = wwi("katalog.md", SWEDISH)
    snapshot = wwi_snapshot()

    result = DictionaryReader(snapshot).read(document, passages)

    assert [(i.table, i.column, i.text) for i in result.items.descriptions] == [
        ("sales_orders", "order_id", "Orderns nummer."),
        ("sales_orders", "order_date", "Dagen ordern togs."),
        ("sales_orders", None, "En rad per order."),
    ]
    rule, other = result.items.rules
    assert other.text == "sales_orders (order_id) joins sales_order_lines (order_id)"
    assert rule.text == "sales_orders (customer_id) joins sales_customers (customer_id)"
    assert rule.about == (
        "sales_orders",
        "sales_customers",
        "sales_orders.customer_id",
        "sales_customers.customer_id",
    )
    assert rule.citation.quote == "(customer_id) -> sales_customers (customer_id)"


ODD = b"""# Fields

| Fld | Typ | Txt |
|---|---|---|
| order_id | int | The order's number. |
| order_date | date | The day it was taken. |
| status | text | Its status. |

# More fields

| Fld | Typ | Txt |
|---|---|---|
| product_id | int | The product. |
| stock_on_hand | int | Units in stock. |
| unit_price | int | Its price. |
"""


def test_a_header_the_words_do_not_settle_is_asked_once_per_shape() -> None:
    document, passages = wwi("odd.md", ODD)
    asked: list[tuple[str, ...]] = []

    def ask(header, rows):
        asked.append(header)
        assert len(rows) == 3
        return HeaderRoles(0, 2)

    reader = DictionaryReader(wwi_snapshot(), ask)
    result = reader.read(document, passages)

    assert asked == [("Fld", "Typ", "Txt")]
    assert reader.calls == 1
    assert {(i.table, i.column) for i in result.items.descriptions} == {
        ("sales_orders", "order_id"),
        ("sales_orders", "order_date"),
        ("sales_orders", "status"),
        ("sales_products", "product_id"),
        ("sales_products", "stock_on_hand"),
        ("sales_products", "unit_price"),
    }


def test_a_table_of_codes_is_not_a_dictionary_and_asks_nothing() -> None:
    """Of the code workbook only the sheet whose rows name the system's
    columns is the dictionary's: its rows describe them."""
    document, passages = wwi("wwi_codes.xlsx")
    asked: list[tuple[str, ...]] = []
    reader = DictionaryReader(wwi_snapshot(), lambda h, r: asked.append(h))

    result = reader.read(document, passages)

    columns = expected()["wwi_codes.xlsx"]["columns"]
    assert [(i.table, i.column, i.text) for i in result.items.descriptions] == [
        (c["table"], c["column"], c["description"]) for c in columns
    ]
    held = [p for p in passages if p.passage_id in result.passages]
    assert [p.sheet for p in held] == ["Order figures"]
    assert (asked, result.unmatched) == ([], [])


FLAT = b"""# Columns

| Table | Column | Description |
|---|---|---|
| sales_orders | order_id | The order's number. |
| sales_products | name | The product's name. |
| archive | old_id | Not ours. |
"""


def test_a_table_with_a_column_of_table_names_describes_several() -> None:
    document, passages = wwi("flat.md", FLAT)

    result = DictionaryReader(wwi_snapshot()).read(document, passages)

    assert [(i.table, i.column) for i in result.items.descriptions] == [
        ("sales_orders", "order_id"),
        ("sales_products", "name"),
    ]
    assert result.unmatched == ["archive"]


def test_a_personal_identifier_in_a_row_is_replaced_in_its_description() -> None:
    data = SWEDISH.replace(
        b"Dagen ordern togs.", b"Fr\xc3\xa5gor till anna.berg@example.se."
    )
    document, passages = wwi("katalog.md", data)

    result = DictionaryReader(wwi_snapshot()).read(document, passages)

    found = {i.column: i for i in result.items.descriptions}
    assert found["order_date"].text == "Frågor till [email_address]."
    assert "anna.berg" not in found["order_date"].citation.quote


def test_an_alias_names_the_table_in_a_heading() -> None:
    data = SWEDISH.replace(b"## sales_orders", b"## ORDERS \xe2\x80\x94 sales_orders")
    document, passages = wwi("katalog.md", data)
    snapshot = wwi_snapshot()
    aliased = replace(
        snapshot,
        tables=tuple(
            replace(t, aliases=("ORDERS",)) if t.name == "sales_orders" else t
            for t in snapshot.tables
        )
        + (CatalogTable("other", "orders_archive", (CatalogColumn("x", "order_id"),)),),
    )

    result = DictionaryReader(aliased).read(document, passages)

    assert {i.table for i in result.items.descriptions} == {"sales_orders"}


ARCHIVE = b"""# Dictionary

## ORDERS_ARCHIVE

Old orders.

| Column | Description |
|---|---|
| order_id | The order's number. |
| customer_id | The customer. |
| order_date | The day. |
"""


def test_a_heading_naming_a_table_the_system_lacks_is_never_another_tables() -> None:
    document, passages = wwi("archive.md", ARCHIVE)

    result = DictionaryReader(wwi_snapshot()).read(document, passages)

    assert result.items.descriptions == []
    assert result.unmatched == ["ORDERS_ARCHIVE"]
    # Still a dictionary section, which the model does not read.
    assert result.sections == 1
    assert result.passages == {
        p.passage_id for p in passages if p.heading.endswith("ORDERS_ARCHIVE")
    }
    assert any(
        "Old orders." in p.text for p in passages if p.passage_id in result.passages
    )


#: The prose is longer than a passage, so the table below it starts one.
GUIDE = (
    b"""# Exporting orders

## How to export

Open the order system and choose Export. The export is one file a day.
"""
    + b"".join(
        b"Step %d of the export checks the file before it is sent on.\n" % n
        for n in range(1, 20)
    )
    + b"""
| Column | Description |
|---|---|
| order_id | The order's number. |
| shipped | Whether it left the warehouse. |

## Who does what

| Role | Description |
|---|---|
| Salesperson | Takes orders. |
"""
)


def test_under_a_heading_naming_no_table_only_the_column_table_is_held_back() -> None:
    document, passages = wwi("export.md", GUIDE)

    result = DictionaryReader(wwi_snapshot()).read(document, passages)

    held = [p for p in passages if p.passage_id in result.passages]
    assert held and all("| order_id |" in p.text for p in held)
    sent = [p.text for p in passages if p.passage_id not in result.passages]
    assert any(text.startswith("Open the order system") for text in sent)
    # A table of roles with their descriptions is not a dictionary.
    assert any("| Salesperson | Takes orders. |" in text for text in sent)
    assert result.sections == 1


GROUPS = b"""# Order figures

What each group of the order's figures means.

| Meaning | Columns | Notes |
|---|---|---|
| Order amounts | `sales_order_lines.quantity`, `sales_order_lines.unit_price` | Per order line. |
| Order dates | `sales_orders.order_date` | In the warehouse's time zone. |
| Archive | `archive.old_id` | Not ours. |

# sales_orders

One row per sales order.

| Column | Description |
|---|---|
| order_date | The day the order was taken. |
"""


def test_a_row_that_names_the_systems_columns_describes_them() -> None:
    """A row of a label, columns of the system and a note describes those
    columns: "Order amounts" beside ``quantity`` and ``unit_price`` in the
    wwi figures table is no Term, and the model never reads the row."""
    document, passages = wwi("figures.md", GROUPS)

    result = DictionaryReader(wwi_snapshot()).read(document, passages)

    # The dictionary's own description of order_date stands.
    assert [(i.table, i.column, i.text) for i in result.items.descriptions] == [
        ("sales_orders", "order_date", "The day the order was taken."),
        ("sales_orders", None, "One row per sales order."),
        ("sales_order_lines", "quantity", "Order amounts: Per order line."),
        ("sales_order_lines", "unit_price", "Order amounts: Per order line."),
    ]
    held = [p.text for p in passages if p.passage_id in result.passages]
    assert any("| Order dates |" in text for text in held)
    assert all(p.passage_id in result.passages for p in passages)
    assert {"sales_order_lines", "quantity", "unit_price"} <= result.identifiers


def test_a_row_names_columns_by_the_source_name_the_dictionarys_heading_gives() -> None:
    """A system read from feature groups has no source names: a table that
    names columns as ``ORDERS.order_date`` still describes them when the
    dictionary's section heading names the table both ways."""
    document, passages = wwi(
        "source.md",
        b"""# Order figures

| Meaning | Columns | Notes |
|---|---|---|
| Order amounts | `ORDER_LINES.quantity`, `ORDER_LINES.unit_price` | Per order line. |
| Order dates | `ORDERS.order_date` | In the warehouse's time zone. |

# ORDERS - `sales_orders`

| Column | Description |
|---|---|
| order_date | The day the order was taken. |

# ORDER_LINES - `sales_order_lines`

| Column | Description |
|---|---|
| quantity | Units ordered. |
""",
    )

    result = DictionaryReader(wwi_snapshot()).read(document, passages)

    assert ("sales_order_lines", "unit_price", "Order amounts: Per order line.") in [
        (i.table, i.column, i.text) for i in result.items.descriptions
    ]
    held = [p.text for p in passages if p.passage_id in result.passages]
    assert any("| Order dates |" in text for text in held)


def test_a_table_that_names_a_column_in_one_row_is_left_to_the_model() -> None:
    document, passages = wwi(
        "one.md",
        b"""# Notes

| Meaning | Columns |
|---|---|
| Order dates | `sales_orders.order_date` |
| Discounts | none yet |
| Returns | see the returns notice |
""",
    )

    result = DictionaryReader(wwi_snapshot()).read(document, passages)

    assert (result.items.descriptions, result.passages) == ([], set())
