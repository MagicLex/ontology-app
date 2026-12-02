# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Split a read document into passages along its structure (HWORKS-3942
plan D3).

Blocks under one heading path, on one PDF page and one sheet, are packed
into passages of up to :data:`TARGET` characters; a passage never spans two
pages, two sheets or two heading paths. A block longer than that is cut at
line breaks, then at sentence ends, then at spaces. A table is split by rows,
each passage beginning with the header row; a sheet's passages carry the
cell range of their rows. A passage shorter than :data:`SHORT` joins the one
before it, or the one after it, under the same heading path when the two
fit :data:`TARGET` together.

A passage's location is the place it starts, ``p<page>/b<block offset>/<n>``
for text (``n`` counts the passages that start in one block) and
``p<page>/b<block offset>/r<first row>`` for a table, so the same file gives
the same passage ids (:func:`~auto_ontology.documents.model.passage_id`) on
every read; a scanned page's passages are placed by the page's hash instead
of its number, ``scan/<page hash>/<n>``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import replace

from auto_ontology.documents.model import (
    SCAN,
    TABLE,
    Block,
    Passage,
    ReadDocument,
)
from auto_ontology.documents.reader import paragraphs

#: Most characters of a passage's text, the heading path above it not
#: counted. multilingual-e5-base reads 512 tokens and cuts the rest: a
#: passage of this size, embedded with its heading path and e5's prefix,
#: stays under that, with room for a table or for text that holds many
#: identifiers, which take more tokens to a character.
TARGET = 1000
#: A passage shorter than this joins the passage before it when it can.
SHORT = 200

_SENTENCE = re.compile(r"(?<=[.!?:;])\s+")
_ROWS = re.compile(r"/r\d+")


def _pieces(text: str, limit: int) -> list[str]:
    """``text`` cut into pieces of at most ``limit`` characters: at line
    breaks, then sentence ends, then spaces, then anywhere."""
    if len(text) <= limit:
        return [text]
    for separator in ("\n", _SENTENCE, " "):
        parts = (
            separator.split(text)
            if isinstance(separator, re.Pattern)
            else text.split(separator)
        )
        if len(parts) > 1:
            joiner = "\n" if separator == "\n" else " "
            return _packed(
                [piece for part in parts for piece in _pieces(part, limit)],
                limit,
                joiner,
            )
    return [text[start : start + limit] for start in range(0, len(text), limit)]


def _packed(parts: Iterable[str], limit: int, joiner: str) -> list[str]:
    """``parts`` joined into as few pieces of at most ``limit`` characters
    as greedy packing gives, each about as long as the others, so a text a
    little over ``limit`` becomes two halves rather than a full piece and a
    scrap."""
    kept = [part for part in parts if part]
    total = sum(len(part) + len(joiner) for part in kept)
    even = -(-total // max(1, -(-total // limit)))
    packed: list[str] = []
    for part in kept:
        if packed and len(packed[-1]) + len(joiner) + len(part) <= min(
            limit, even + len(part) // 2
        ):
            packed[-1] = f"{packed[-1]}{joiner}{part}"
        else:
            packed.append(part)
    return packed


def _line(cells: Iterable[str]) -> str:
    return "| " + " | ".join(cell.replace("\n", " ") for cell in cells) + " |"


def _table(block: Block, limit: int) -> Iterator[Passage]:
    header = _line(block.header) if any(block.header) else ""
    room = max(limit - len(header) - 1, limit // 2)
    start = 0
    while start < len(block.rows):
        lines: list[str] = []
        end = start
        while end < len(block.rows):
            line = _line(block.rows[end])
            if lines and sum(len(x) + 1 for x in lines) + len(line) > room:
                break
            lines.append(line)
            end += 1
        cell_range = None
        if block.columns and block.row_numbers:
            first, last = block.columns
            cell_range = (
                f"{first}{block.row_numbers[start]}:{last}{block.row_numbers[end - 1]}"
            )
        texts = _pieces("\n".join(lines), room)
        for n, text in enumerate(texts):
            yield Passage(
                location=f"p{block.page or 0}/b{block.offset}/r{start}"
                + (f"/{n}" if n else ""),
                text=f"{header}\n{text}" if header else text,
                headings=block.headings,
                page=block.page,
                sheet=block.sheet,
                cell_range=cell_range,
                offset=block.offset,
            )
        start = end
    if not block.rows and header:
        yield Passage(
            location=f"p{block.page or 0}/b{block.offset}/r0",
            text=header,
            headings=block.headings,
            page=block.page,
            sheet=block.sheet,
            offset=block.offset,
        )


def _section(blocks: list[Block], limit: int) -> Iterator[Passage]:
    """The passages of blocks that share a page, sheet and heading path."""
    first = blocks[0]
    current: list[str] = []
    start: tuple[int, int] | None = None
    counts: dict[int, int] = {}

    def emit() -> Iterator[Passage]:
        nonlocal start
        if current and start is not None:
            offset, n = start
            yield Passage(
                location=f"p{first.page or 0}/b{offset}/{n}",
                text="\n".join(current),
                headings=first.headings,
                page=first.page,
                sheet=first.sheet,
                offset=offset,
            )
        current.clear()
        start = None

    for block in blocks:
        if block.kind == TABLE:
            yield from emit()
            yield from _table(block, limit)
            continue
        for piece in _pieces(block.text, limit):
            if current and sum(len(x) + 1 for x in current) + len(piece) > limit:
                yield from emit()
            if start is None:
                n = counts.get(block.offset, 0)
                counts[block.offset] = n + 1
                start = (block.offset, n)
            current.append(piece)
    yield from emit()


def _joined(passages: list[Passage], limit: int) -> list[Passage]:
    """``passages`` with each short one of text joined to its neighbour of
    the same page, sheet and heading path when the two fit ``limit``: to the
    text before it, else to the passage after it, which may hold table rows,
    as a table's caption joins the table."""
    out: list[Passage] = []
    for passage in passages:
        before = out[-1] if out else None
        if before is None or not _together(before, passage, limit):
            out.append(passage)
        elif (
            len(passage.text) < SHORT
            and not _ROWS.search(passage.location)
            and (not _ROWS.search(before.location))
        ):
            out[-1] = replace(before, text=f"{before.text}\n{passage.text}")
        elif len(before.text) < SHORT and not _ROWS.search(before.location):
            out[-1] = replace(passage, text=f"{before.text}\n{passage.text}")
        else:
            out.append(passage)
    return out


def _together(before: Passage, after: Passage, limit: int) -> bool:
    return (before.page, before.sheet, before.headings) == (
        after.page,
        after.sheet,
        after.headings,
    ) and len(before.text) + 1 + len(after.text) <= limit


def split(document: ReadDocument, *, limit: int = TARGET) -> list[Passage]:
    """The passages of ``document`` in reading order."""
    passages: list[Passage] = []
    section: list[Block] = []
    for block in document.blocks:
        if section and (block.page, block.sheet, block.headings) != (
            section[0].page,
            section[0].sheet,
            section[0].headings,
        ):
            passages.extend(_section(section, limit))
            section = []
        section.append(block)
    if section:
        passages.extend(_section(section, limit))
    return _joined(passages, limit)


def split_scan(
    text: str,
    *,
    page: int,
    page_hash: str,
    headings: tuple[str, ...] = (),
    limit: int = TARGET,
) -> list[Passage]:
    """The passages of what a vision model read on ``page``, placed by
    ``page_hash``."""
    pieces = _packed(
        (piece for part in paragraphs(text) for piece in _pieces(part, limit)),
        limit,
        "\n",
    )
    return [
        Passage(
            location=f"scan/{page_hash}/{n}",
            text=piece,
            headings=headings,
            page=page,
            origin=SCAN,
            page_hash=page_hash,
        )
        for n, piece in enumerate(pieces)
    ]
