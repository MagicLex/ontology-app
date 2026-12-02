# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The splitter's invariants, and the labelled items' quotes in its
passages."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from auto_ontology.documents.model import (
    PARAGRAPH,
    SCAN,
    TABLE,
    Block,
    ReadDocument,
    document_id,
    passage_id,
)
from auto_ontology.documents.reader import read
from auto_ontology.documents.splitter import TARGET, split, split_scan

FIXTURES = Path(__file__).parent / "fixtures" / "wwi"
FIXTURES_SV = Path(__file__).parent / "fixtures" / "wwi_sv"
NAMES = sorted(path.name for path in FIXTURES.iterdir() if path.suffix != ".yaml")


def _words(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("name", NAMES)
def test_no_passage_is_longer_than_the_target(name: str) -> None:
    passages = split(read(name, (FIXTURES / name).read_bytes()))
    assert passages
    assert max(len(passage.text) for passage in passages) <= TARGET


@pytest.mark.parametrize("name", NAMES)
def test_a_file_read_twice_gives_the_same_distinct_passage_ids(name: str) -> None:
    data = (FIXTURES / name).read_bytes()
    document = document_id(f"Resources/wwi/{name}")
    first = [passage_id(document, p.location) for p in split(read(name, data))]
    second = [passage_id(document, p.location) for p in split(read(name, data))]
    assert first == second
    assert len(set(first)) == len(first)
    assert all(re.fullmatch(r"[0-9a-f]{32}", key) for key in first)


def _paragraphs(page: int, *texts: str, headings: tuple[str, ...] = ()) -> list:
    return [
        Block(PARAGRAPH, text, headings, page=page, offset=offset)
        for offset, text in enumerate(texts)
    ]


def test_every_character_is_kept_and_no_passage_spans_two_pages() -> None:
    sentence = "The order system checks the credit limit of the customer. "
    blocks = (
        _paragraphs(1, sentence * 40, "Short closing line.")
        + _paragraphs(2, "A second page.", sentence * 3)
        + _paragraphs(3, "x" * 3000)
    )
    passages = split(ReadDocument("pdf", tuple(blocks), 3))
    for page in (1, 2, 3):
        on_page = [p for p in passages if p.page == page]
        written = "".join(b.text for b in blocks if b.page == page).split()
        assert "".join("".join(p.text for p in on_page).split()) == "".join(written)
    assert max(len(p.text) for p in passages) <= TARGET
    assert len({p.location for p in passages}) == len(passages)


def test_a_long_block_is_cut_into_even_pieces_at_sentence_ends() -> None:
    sentence = "Each order line names one product and its quantity. "
    passages = split(ReadDocument("text", tuple(_paragraphs(0, sentence * 26))))
    lengths = [len(p.text) for p in passages]
    assert len(passages) == 2
    assert abs(lengths[0] - lengths[1]) < len(sentence) * 2
    assert all(p.text.endswith(".") for p in passages)


def test_a_change_on_one_page_leaves_the_ids_of_the_others() -> None:
    before = _paragraphs(1, "Page one stays.") + _paragraphs(2, "Page two before.")
    after = _paragraphs(1, "Page one stays.") + _paragraphs(
        2, "A new first paragraph.", "Page two after."
    )

    def ids(blocks: list) -> dict:
        return {
            p.page: p.location for p in split(ReadDocument("pdf", tuple(blocks), 2))
        }

    assert ids(before)[1] == ids(after)[1]


def test_a_table_is_split_by_rows_with_its_header_in_every_passage() -> None:
    rows = tuple(
        (f"column_{n}", f"The value of column {n}, described at length." * 2)
        for n in range(80)
    )
    table = Block(
        TABLE,
        headings=("Prices",),
        sheet="Prices",
        header=("Column", "Description"),
        rows=rows,
        row_numbers=tuple(range(5, 85)),
        columns=("B", "C"),
    )
    passages = split(ReadDocument("xlsx", (table,)))
    assert len(passages) > 3
    covered = []
    for passage in passages:
        lines = passage.text.split("\n")
        assert lines[0] == "| Column | Description |"
        covered += [line.split(" | ")[0].removeprefix("| ") for line in lines[1:]]
        first, last = re.fullmatch(r"B(\d+):C(\d+)", passage.cell_range).groups()
        assert (int(first), int(last)) == (
            5 + int(lines[1].split("_")[1].split(" ")[0]),
            5 + int(lines[-1].split("_")[1].split(" ")[0]),
        )
        assert len(passage.text) <= TARGET
    assert covered == [name for name, _ in rows]


def test_a_short_caption_joins_the_table_after_it() -> None:
    blocks = (
        Block(PARAGRAPH, "One row per customer.", ("sales_customers",), offset=0),
        Block(
            TABLE,
            headings=("sales_customers",),
            offset=1,
            header=("Column", "Description"),
            rows=(("customer_id", "The customer's number."),),
        ),
    )
    (passage,) = split(ReadDocument("markdown", blocks))
    assert passage.text.split("\n")[:2] == [
        "One row per customer.",
        "| Column | Description |",
    ]


def test_a_passage_embeds_its_heading_path_above_its_text() -> None:
    blocks = _paragraphs(0, "A backorder waits for stock.", headings=("Glossary", "B"))
    (passage,) = split(ReadDocument("markdown", tuple(blocks)))
    assert passage.heading == "Glossary > B"
    assert passage.embedded_text() == "Glossary > B\n\nA backorder waits for stock."


def test_a_scanned_page_is_placed_by_its_hash() -> None:
    passages = split_scan(
        "Returns policy\n\nGoods may be returned within 30 days.",
        page=4,
        page_hash="ab" * 32,
    )
    assert [(p.location, p.page, p.origin) for p in passages] == [
        (f"scan/{'ab' * 32}/0", 4, SCAN)
    ]
    moved = split_scan(
        "Returns policy\n\nGoods may be returned within 30 days.",
        page=5,
        page_hash="ab" * 32,
    )
    assert [p.location for p in moved] == [p.location for p in passages]


def _passage_where(passage, where: dict) -> bool:
    if "page" in where:
        return passage.page == where["page"]
    if "sheet" in where:
        return passage.sheet == where["sheet"]
    return list(passage.headings) == where["heading"]


def _items(document: dict):
    for kind, items in document.items():
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    yield kind, item
                    for step in item.get("steps", ()):
                        yield "steps", {**step, "where": item["where"]}


@pytest.mark.parametrize("fixtures, least", [(FIXTURES, 80), (FIXTURES_SV, 30)])
def test_every_labelled_quote_is_in_a_passage_where_the_label_says(
    fixtures: Path, least: int
) -> None:
    labelled = yaml.safe_load((fixtures / "expected.yaml").read_text())["documents"]
    assert sorted(labelled) == sorted(
        path.name for path in fixtures.iterdir() if path.suffix != ".yaml"
    )
    checked = 0
    for name, document in labelled.items():
        passages = split(read(name, (fixtures / name).read_bytes()))
        for kind, item in _items(document):
            if "quote" not in item or item.get("origin") == SCAN:
                continue
            quote = _words(item["quote"])
            assert any(
                quote in _words(p.text) and _passage_where(p, item["where"])
                for p in passages
            ), (name, kind, item["quote"])
            checked += 1
    relations = [
        item
        for document in labelled.values()
        for item in document.get("relationships", ())
    ]
    assert {item["type"] for item in relations} == {"IS_A", "PART_OF", "RELATED_TO"}
    assert all(
        item.get("name") and item.get("cardinality")
        for item in relations
        if item["type"] == "RELATED_TO"
    )
    assert checked > least
