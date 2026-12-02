# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""What the reader makes of a file, and what the splitter makes of that.

Every format reads into one shape, :class:`ReadDocument`: blocks in reading
order, each with the heading path above it and its place in the file (a PDF
page, a sheet and its rows, a block's index). The splitter and the data
dictionary reader of HWORKS-3942 P2 work on that shape alone.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

#: Block kinds. A heading is not a block: it is the heading path of the
#: blocks below it.
PARAGRAPH = "paragraph"
LIST = "list"
CODE = "code"
TABLE = "table"

#: Where a passage's text came from: the file's own text, or a vision model's
#: reading of a page without a text layer (plan D12).
TEXT = "text"
SCAN = "scan"


class DocumentError(Exception):
    """One file cannot be read: too large, encrypted, broken or of a format
    the reader does not take. The message says which, for the documents row."""


@dataclass(frozen=True)
class Block:
    """A paragraph, list, code block or table of a file.

    ``offset`` is the block's index among the blocks of its PDF page, or of
    the file for the other formats. A table has ``header`` and ``rows`` and
    no ``text``; one read from a sheet also has ``sheet``, the sheet row of
    each row in ``row_numbers`` and its first and last column letters in
    ``columns``.
    """

    kind: str
    text: str = ""
    headings: tuple[str, ...] = ()
    page: int | None = None
    sheet: str | None = None
    offset: int = 0
    header: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    row_numbers: tuple[int, ...] = ()
    columns: tuple[str, str] | None = None


@dataclass(frozen=True)
class UnreadPage:
    """A PDF page that shows something but has no text layer, which only a
    scan reads (plan D12): its 1-based number, the hash of what it draws
    (:func:`~auto_ontology.documents.reader.page_hash`) and the heading
    path of the outline at it."""

    number: int
    page_hash: str
    headings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReadDocument:
    """One file as the reader found it; ``pages`` is a PDF's page count, 0
    for the other formats."""

    format: str
    blocks: tuple[Block, ...]
    pages: int = 0
    unread: tuple[UnreadPage, ...] = ()

    @property
    def pages_without_text(self) -> tuple[int, ...]:
        return tuple(page.number for page in self.unread)


@dataclass(frozen=True)
class Passage:
    """A piece of a document small enough to embed, with its place.

    ``location`` names the place within the document and with the document's
    id makes :attr:`passage_id`, so a file read twice unchanged gives the
    same ids. ``page_hash`` is set on a scanned page's passages: their place
    is that page's content, which survives a new version of the file that
    leaves the page alone.
    """

    location: str
    text: str
    headings: tuple[str, ...] = ()
    page: int | None = None
    sheet: str | None = None
    cell_range: str | None = None
    offset: int = 0
    origin: str = TEXT
    page_hash: str | None = None
    #: The kinds of personal identifier taken out of ``text``
    #: (:mod:`auto_ontology.pii_detection.text`).
    personal: tuple[str, ...] = field(default=())

    @property
    def heading(self) -> str:
        return " > ".join(self.headings)

    def embedded_text(self) -> str:
        """What is embedded: the heading path above the text, since a
        passage that says "Synonyms: buyer" means nothing without it."""
        return f"{self.heading}\n\n{self.text}" if self.headings else self.text


def key(*parts: str) -> str:
    """A 32-hex key of ``parts``: one token, which an embedding index's
    filter matches exactly where it splits other text into words."""
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def document_id(path: str) -> str:
    """The id of the document at project-relative ``path``."""
    return key("document", path)


def passage_id(document: str, location: str) -> str:
    return key(document, location)
