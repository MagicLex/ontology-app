# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The reader on the wwi example documents and on files it refuses."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from auto_ontology.documents.model import CODE, LIST, PARAGRAPH, TABLE, DocumentError
from auto_ontology.documents.reader import page_hash, read

FIXTURES = Path(__file__).parent / "fixtures" / "wwi"


def _read(name: str):
    return read(name, (FIXTURES / name).read_bytes())


def test_a_pdf_is_read_page_by_page_under_its_outline() -> None:
    document = _read("wwi_glossary.pdf")
    assert (document.format, document.pages, document.unread) == ("pdf", 4, ())
    assert {block.page for block in document.blocks} == {1, 2, 3, 4}
    assert {block.headings for block in document.blocks if block.page == 1} == {
        ("Terms",)
    }
    assert {block.headings for block in document.blocks if block.page == 2} == {
        ("Acronyms",)
    }
    assert {block.headings for block in document.blocks if block.page == 3} == {
        ("More terms",)
    }
    assert {block.headings for block in document.blocks if block.page == 4} == {
        ("Order desk words",)
    }
    first = [block for block in document.blocks if block.page == 1]
    assert [block.offset for block in first] == list(range(len(first)))
    customer = next(block for block in first if block.text.startswith("Customer\n"))
    assert "Synonyms: client, buyer; Swedish: kund." in customer.text


def test_a_pdf_page_without_text_is_reported_with_its_hash() -> None:
    document = _read("wwi_returns_notice.pdf")
    assert document.pages == 2
    assert document.pages_without_text == (2,)
    (page,) = document.unread
    assert len(page.page_hash) == 64
    assert {block.page for block in document.blocks} == {1}


def _pdf(*contents: bytes, images: bool = False) -> bytes:
    from dev_tools.wwi_documents import Pdf

    grey = (2, 2, b"\x00\xff\xff\x00") if images else None
    return Pdf().write(list(contents), images={1: grey} if grey else None)


def test_a_blank_page_is_neither_text_nor_a_page_to_scan() -> None:
    from dev_tools.wwi_documents import page_content

    document = read("blank.pdf", _pdf(page_content([("x", 11, False)])))
    assert (document.pages, document.blocks, document.unread) == (1, (), ())
    pictured = read("picture.pdf", _pdf(b"q 100 0 0 100 0 0 cm /Im1 Do Q", images=True))
    assert pictured.pages_without_text == (1,)


def test_the_page_hash_survives_a_resave_and_a_change_elsewhere() -> None:
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ContentStream

    data = (FIXTURES / "wwi_returns_notice.pdf").read_bytes()

    def hashes(pdf: bytes) -> list[str]:
        return [page_hash(page) for page in PdfReader(io.BytesIO(pdf)).pages]

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    for page in writer.pages:
        page.compress_content_streams(level=1)
    resaved = io.BytesIO()
    writer.write(resaved)

    first = writer.pages[0]
    content = ContentStream(first.get_contents(), writer)
    content.set_data(content.get_data() + b"\nq 0 0 1 rg 10 10 50 50 re f Q\n")
    first.replace_contents(content)
    changed = io.BytesIO()
    writer.write(changed)

    before, after_resave, after_change = (
        hashes(data),
        hashes(resaved.getvalue()),
        hashes(changed.getvalue()),
    )
    assert resaved.getvalue() != data
    assert after_resave == before
    assert after_change[1] == before[1]
    assert after_change[0] != before[0]


def test_a_docx_keeps_headings_lists_and_tables_in_order() -> None:
    document = _read("wwi_order_guide.docx")
    assert document.format == "docx"
    kinds = [block.kind for block in document.blocks]
    assert kinds == [
        PARAGRAPH,
        PARAGRAPH,
        LIST,
        PARAGRAPH,
        LIST,
        LIST,
        PARAGRAPH,
        TABLE,
    ]
    title = "Wide World Importers: order to delivery guide"
    steps = document.blocks[2]
    assert steps.headings == (title, "Taking a sales order")
    assert steps.text.splitlines()[0].startswith("1. The salesperson records")
    assert steps.text.splitlines()[3].startswith("4. ")
    rules = document.blocks[5]
    assert rules.text.splitlines()[0] == (
        "- An order with status Cancelled is left out of revenue."
    )
    table = document.blocks[-1]
    assert table.header == ("Role", "System", "Process")
    assert table.rows[0] == ("Salesperson", "Order system", "Taking a sales order")
    assert table.headings == (title, "Roles and systems")


def test_an_xlsx_sheet_is_a_table_with_its_header_and_cells() -> None:
    document = _read("wwi_codes.xlsx")
    assert [block.sheet for block in document.blocks] == [
        "Order status",
        "Customer category",
        "Sales territory",
        "Stock class",
        "Buying group",
        "Delivery method",
        "Order figures",
    ]
    status = document.blocks[0]
    assert status.kind == TABLE
    assert status.header == ("Code", "Name", "Description", "Counts as revenue")
    assert status.rows[2][:2] == ("C", "Cancelled")
    assert status.row_numbers == (2, 3, 4)
    assert status.columns == ("A", "D")


def test_an_xlsx_sheet_is_trimmed_to_the_cells_that_hold_values() -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Prices"
    sheet["C3"] = "Product"
    sheet["D3"] = "Price"
    sheet["C4"] = "Mug"
    sheet["D4"] = 13.0
    sheet["C6"] = "Socks"
    workbook.create_sheet("Empty")
    data = io.BytesIO()
    workbook.save(data)
    (block,) = read("prices.xlsx", data.getvalue()).blocks
    assert (block.header, block.rows) == (
        ("Product", "Price"),
        (("Mug", "13"), ("Socks", "")),
    )
    assert (block.row_numbers, block.columns) == ((4, 6), ("C", "D"))


def test_markdown_is_read_by_its_structure() -> None:
    document = _read("wwi_handbook.md")
    assert document.format == "markdown"
    assert not any("SPDX" in block.text for block in document.blocks)
    handbook = "Wide World Importers sales handbook"
    code = next(block for block in document.blocks if block.kind == CODE)
    assert code.text.startswith("SELECT SUM(l.quantity * l.unit_price)")
    assert code.headings == (handbook, "2. Closing a month")
    tables = [block for block in document.blocks if block.kind == TABLE]
    assert [table.headings[-1] for table in tables] == [
        "sales_orders",
        "sales_order_lines",
        "sales_customers",
        "STOCK_ITEMS - sales_products",
        "4. Report figures",
        "6. How to read the dictionary",
    ]
    assert tables[0].header == ("Column", "Description")
    assert tables[0].rows[0] == ("`order_id`", "The order's number, unique per order.")
    described = [
        block
        for block in document.blocks
        if block.kind == PARAGRAPH and block.headings[-1:] == ("sales_orders",)
    ]
    assert described[0].text.startswith("One row per sales order")


def test_markdown_setext_headings_comments_lists_and_escaped_pipes() -> None:
    text = (
        'Returns\n=======\n\n<!-- a note\nover lines -->\n<a id="x"></a>\n'
        "- first item\n  goes on\n- second item\n\nAfter the list.\n\n"
        "| Code | Meaning |\n| --- | --- |\n| A\\|B | either |\n"
    )
    blocks = read("notes.md", text.encode()).blocks
    assert [(block.kind, block.text) for block in blocks[:2]] == [
        (LIST, "- first item goes on\n- second item"),
        (PARAGRAPH, "After the list."),
    ]
    assert {block.headings for block in blocks} == {("Returns",)}
    assert blocks[2].rows == (("A|B", "either"),)


def test_plain_text_is_paragraphs_in_any_common_encoding() -> None:
    text = "Översikt\nav regler.\n\nAndra stycket."
    for data in (text.encode("utf-8"), text.encode("cp1252"), text.encode("utf-16")):
        blocks = read("rules.txt", data).blocks
        assert [block.text for block in blocks] == [
            "Översikt\nav regler.",
            "Andra stycket.",
        ]


def test_an_encrypted_pdf_is_read_only_without_a_password() -> None:
    from pypdf import PdfReader, PdfWriter

    data = (FIXTURES / "wwi_glossary.pdf").read_bytes()

    def encrypted(user: str) -> bytes:
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
        writer.encrypt(user_password=user, owner_password="owner", algorithm="RC4-128")
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()

    assert read("open.pdf", encrypted("")).pages == 4
    with pytest.raises(DocumentError, match="encrypted with a password"):
        read("locked.pdf", encrypted("secret"))


@pytest.mark.parametrize(
    "name, data, message",
    [
        ("broken.pdf", b"%PDF-1.4\nnot a pdf", "the pdf file cannot be read"),
        ("broken.docx", b"PK\x03\x04 not a zip", "the docx file cannot be read"),
        ("broken.xlsx", b"not a workbook", "the xlsx file cannot be read"),
        ("slides.pptx", b"PK", r"\.pptx is not read"),
        ("README", b"text", "no suffix is not read"),
    ],
)
def test_a_file_that_cannot_be_read_is_one_document_error(
    name: str, data: bytes, message: str
) -> None:
    with pytest.raises(DocumentError, match=message):
        read(name, data)


def test_a_file_over_the_size_cap_is_refused_before_it_is_parsed() -> None:
    with pytest.raises(DocumentError, match="more than the 10 read"):
        read("big.md", b"x" * 11, max_bytes=10)
