# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""A data dictionary in a document, read by its structure (HWORKS-3942 plan
D5): no model call per row.

A dictionary table is a table of the document whose rows describe the
columns of one table of the system:

* under a heading that names the table, by its feature group's name or its
  source table's (``sales_orders``, ``ORDERS - sales_orders``), the
  section's first paragraph before any table is the table's description.
  The other name such a heading gives the table (``ORDERS``) names it in
  the rest of the document too, so that a system read from feature groups,
  which records no source names, still knows ``ORDERS.order_date``;
* a table with a column of the table's column names, wherever it is,
  unless its heading reads as the name of another table; one with a column
  of table names too describes the columns of several.

Which column of a dictionary table holds the column names and which their
descriptions is read from its header when the header says so in plain
English or Swedish (``Column``, ``Kolumn``, ``Description``,
``Beskrivning``); otherwise the model is asked once per header
(:data:`AskRoles`), and the answer serves every table with that header.
Each row then gives the column it names its description, in code.

A row whose table or column the system does not have, and a dictionary
table under a heading that names a table the system does not have, are
counted as unmatched and make nothing: their text stays searchable as
passages. A join
the section states between its table and another of the system, ``(acct_id)
→ account (id)``, becomes a business rule about the two. Every item cites
the passage its row or paragraph is in (:mod:`.quotes`).

A table of another shape whose rows name the system's columns as
``table.column`` in one of their cells, what a group of columns means, the
columns and a note, describes those columns: each named column gets the
row's other cells as its description, the first as a label (``Order
amounts: Per order line.``), unless a dictionary table of the document
describes it. Its passages are not the model's either, so its labels make
no Term (HWORKS-3744).

A section, the blocks under one heading path, is a dictionary section when
it holds a table of column descriptions: one read above, or one whose
header names a column of column names (:data:`COLUMN_WORDS`: ``Column``,
``Field``, ``Feature``, ``Attribute``, ``Variable`` and their Swedish) and a
column of descriptions, whether or not the system has its table. Its
passages are never the model's (:attr:`DictionaryResult.passages`): all of
them when its heading names a table, the system's or an identifier with
``_`` or in capitals that is none of the system's; otherwise those of its
tables of column descriptions, and the rest of the section is read as any
other text. A table of anything else, roles, codes or terms with their
meanings, does not make its section a dictionary section.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace

from auto_ontology.documents.items import (
    CatalogColumn,
    CatalogTable,
    Citation,
    DescriptionItem,
    Extraction,
    RuleItem,
    Snapshot,
)
from auto_ontology.documents.model import LIST, PARAGRAPH, TABLE, Block, ReadDocument
from auto_ontology.documents.quotes import locate, normalised
from auto_ontology.documents.store import PassageRow
from auto_ontology.pii_detection.text import fold, redact


@dataclass(frozen=True)
class HeaderRoles:
    """Which column of a table holds what, by index; ``None`` for none."""

    name: int | None
    description: int | None
    table: int | None = None


#: ``(header, sample rows) -> roles``: the model's reading of a header the
#: words below do not settle; ``None`` when it cannot tell.
AskRoles = Callable[[tuple[str, ...], tuple[tuple[str, ...], ...]], HeaderRoles | None]

#: Header words, folded, of the column that names the columns, in the order
#: they win when a header has several.
NAME_WORDS = (
    "column",
    "column name",
    "kolumn",
    "kolumnnamn",
    "field",
    "field name",
    "falt",
    "faltnamn",
    "feature",
    "feature name",
    "attribute",
    "attribut",
    "variable",
    "variabel",
    "name",
    "namn",
)
DESCRIPTION_WORDS = (
    "description",
    "beskrivning",
    "meaning",
    "betydelse",
    "definition",
    "explanation",
    "forklaring",
    "comment",
    "comments",
    "kommentar",
    "notes",
    "anmarkning",
)
TABLE_WORDS = (
    "table",
    "table name",
    "tabell",
    "tabellnamn",
    "feature group",
    "entity",
)
#: Rows shown to the model with a header it is asked about.
SAMPLE_ROWS = 3
#: The share of a table's names that must be the columns of one system
#: table for it to describe that table when no heading names one.
OWNED_SHARE = 0.8
#: The share of a table's rows that must name the system's columns for it
#: to describe them (:meth:`DictionaryReader._groups`).
GROUPED_SHARE = 0.5

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_$#]*")
_CELL_MARKUP = re.compile(r"[`*'\"]")
_ARROW = re.compile(r"→|->|⟶|=>")
_JOIN = re.compile(
    r"\(([^()]+)\)\s*(?:→|->|⟶|=>)\s*[`'\"]?([A-Za-z_][\w$#.]*)[`'\"]?\s*"
    r"\(([^()]+)\)"
)
_ITEM_MARKER = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])\s+")
_QUALIFIED = re.compile(r"([A-Za-z_][\w$#]*)\.([A-Za-z_][\w$#]*)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


#: The header words of a column of names that name columns, not things: a
#: table headed by one of them is a dictionary whatever it matches.
COLUMN_WORDS = NAME_WORDS[: NAME_WORDS.index("name")]


@dataclass
class DictionaryResult:
    """What the dictionary sections of one document gave."""

    items: Extraction = field(default_factory=Extraction)
    #: The passages of the dictionary tables and sections, which the model
    #: is not asked about.
    passages: set[str] = field(default_factory=set)
    #: Dictionary sections, the system's tables or not.
    sections: int = 0
    #: ``table`` or ``table.column`` as the document names them, for each
    #: entry the system does not have.
    unmatched: list[str] = field(default_factory=list)
    dropped: Counter[str] = field(default_factory=Counter)
    #: The names of tables and columns the dictionary sections give, the
    #: system's or not: never a Term (:mod:`.vocabulary`).
    identifiers: set[str] = field(default_factory=set)

    @property
    def tables(self) -> int:
        """Tables given a description."""
        return sum(item.column_id is None for item in self.items.descriptions)

    @property
    def columns(self) -> int:
        """Columns given a description."""
        return sum(item.column_id is not None for item in self.items.descriptions)


def _header_key(header: Sequence[str]) -> tuple[str, ...]:
    return tuple(normalised(_CELL_MARKUP.sub("", fold(cell))) for cell in header)


def plain_roles(header: Sequence[str]) -> HeaderRoles | None:
    """The roles a header's words settle, or ``None`` when they do not name
    both the column of names and the column of descriptions."""
    cells = _header_key(header)

    def first(words: Sequence[str], taken: set[int]) -> int | None:
        for word in words:
            for index, cell in enumerate(cells):
                if cell == word and index not in taken:
                    return index
        return None

    table = first(TABLE_WORDS, set())
    taken = {table} if table is not None else set()
    name = first(NAME_WORDS, taken)
    if name is None:
        return None
    description = first(DESCRIPTION_WORDS, taken | {name})
    if description is None:
        return None
    return HeaderRoles(name, description, table)


def cell_name(cell: str) -> str | None:
    """The identifier a cell of names holds: ``order_id`` of
    ```order_id` (PK)``."""
    found = _IDENTIFIER.search(_CELL_MARKUP.sub("", cell))
    return found[0] if found else None


def _line(cells: Iterable[str]) -> str:
    """A row as the splitter writes it into a passage."""
    return "| " + " | ".join(cell.replace("\n", " ") for cell in cells) + " |"


def _sections(document: ReadDocument) -> list[list[Block]]:
    sections: list[list[Block]] = []
    for block in document.blocks:
        if sections and sections[-1][0].headings == block.headings:
            sections[-1].append(block)
        else:
            sections.append([block])
    return sections


class DictionaryReader:
    """Reads the dictionary tables of documents against ``snapshot``, the
    system's tables, asking ``ask`` about headers it cannot read and
    remembering each answer for the run. ``role_words`` are the role
    e-mail words of the documents' entry, which redaction keeps."""

    def __init__(
        self,
        snapshot: Snapshot,
        ask: AskRoles | None = None,
        role_words: Iterable[str] = (),
    ) -> None:
        self._system = snapshot
        self._snapshot = snapshot
        self._ask = ask
        self._role_words = tuple(role_words)
        self._asked: dict[tuple[str, ...], HeaderRoles | None] = {}
        #: Headers the model was asked about.
        self.calls = 0

    def read(
        self, document: ReadDocument, passages: Sequence[PassageRow]
    ) -> DictionaryResult:
        """The descriptions and joins of ``document``'s dictionary tables,
        citing ``passages``, its passages as stored."""
        self._snapshot = self._with_heading_names(document)
        result = DictionaryResult()
        grouped: list[DescriptionItem] = []
        for blocks in _sections(document):
            headings = blocks[0].headings
            named = self._named(headings)
            tables = [block for block in blocks if block.kind == TABLE]
            read = [self._table(block, named, passages, result) for block in tables]
            for block, was in zip(tables, read, strict=True):
                if not was and not _of_columns(block):
                    grouped += self._groups(block, passages, result)
            columns = [
                block
                for block, was in zip(tables, read, strict=True)
                if was or _of_columns(block)
            ]
            if not columns:
                continue
            result.sections += 1
            result.identifiers.update(self._identifiers(headings, columns))
            if named is not None and any(read):
                self._section(named, blocks, passages, result)
            elif named is not None or self._foreign(headings):
                result.passages.update(_section_passages(blocks, passages))
            else:
                for block in columns:
                    result.passages.update(_passages(block, passages))
            if not any(read):
                result.unmatched.append(headings[-1] if headings else "(no heading)")
        described = {item.column_id for item in result.items.descriptions}
        result.items.descriptions += [
            item for item in grouped if item.column_id not in described
        ]
        return result

    def _with_heading_names(self, document: ReadDocument) -> Snapshot:
        """The system with each table also named as the heading of its
        section in ``document`` names it beside its own name: the other
        identifiers of a heading that names one table and has a table under
        it. What an earlier document's headings gave is not kept."""
        more: dict[str, set[str]] = defaultdict(set)
        for blocks in _sections(document):
            headings = blocks[0].headings
            table = _heading_table(headings, self._system)
            if table is None or not any(block.kind == TABLE for block in blocks):
                continue
            own = {table.name.casefold(), *(a.casefold() for a in table.aliases)}
            more[table.id].update(
                token
                for token in _IDENTIFIER.findall(headings[-1])
                if token.casefold() not in own and _written_as_table(token)
            )
        if not any(more.values()):
            return self._system
        return replace(
            self._system,
            tables=tuple(
                replace(t, aliases=(*t.aliases, *sorted(more.get(t.id, ()))))
                for t in self._system.tables
            ),
        )

    def _identifiers(
        self, headings: tuple[str, ...], tables: Sequence[Block]
    ) -> set[str]:
        """The table names the heading of a dictionary section gives and the
        column names in its tables' column of names."""
        found = {
            token
            for token in _IDENTIFIER.findall(headings[-1] if headings else "")
            if _written_as_table(token) or self._snapshot.table_named(token) is not None
        }
        for block in tables:
            roles = plain_roles(block.header) or self._asked.get(
                _header_key(block.header)
            )
            if roles is None or roles.name is None:
                continue
            found.update(
                name
                for row in block.rows
                if roles.name < len(row) and (name := cell_name(row[roles.name]))
            )
        return found

    def _foreign(self, headings: tuple[str, ...]) -> bool:
        """Whether the last heading reads as the name of a table the system
        does not have: an identifier with ``_`` or in capitals."""
        return bool(headings) and any(
            _written_as_table(token) and self._snapshot.table_named(token) is None
            for token in _IDENTIFIER.findall(headings[-1])
        )

    # region Tables and their roles

    def _named(self, headings: tuple[str, ...]) -> CatalogTable | None:
        return _heading_table(headings, self._snapshot)

    def _roles(
        self, block: Block, candidate: Callable[[int], bool]
    ) -> HeaderRoles | None:
        roles = plain_roles(block.header)
        if roles is not None:
            return roles
        if self._ask is None or not any(
            candidate(index) for index in range(len(block.header))
        ):
            return None
        signature = _header_key(block.header)
        if signature not in self._asked:
            self.calls += 1
            self._asked[signature] = self._ask(
                tuple(block.header), tuple(block.rows[:SAMPLE_ROWS])
            )
        return self._asked[signature]

    def _matches(self, block: Block, index: int, table: CatalogTable) -> int:
        return sum(
            1
            for row in block.rows
            if index < len(row)
            and (name := cell_name(row[index])) is not None
            and table.column(name) is not None
        )

    def _owner(self, block: Block, index: int) -> CatalogTable | None:
        """The one system table of which at least :data:`OWNED_SHARE` of the
        names in column ``index``, and two at least, are columns: names such
        as ``name`` and ``category`` are columns of many tables."""
        counts = [(self._matches(block, index, t), t) for t in self._snapshot.tables]
        best = max((count for count, _ in counts), default=0)
        winners = [table for count, table in counts if count == best]
        if best < max(2, OWNED_SHARE * len(block.rows)) or len(winners) != 1:
            return None
        return winners[0]

    def _table(
        self,
        block: Block,
        named: CatalogTable | None,
        passages: Sequence[PassageRow],
        result: DictionaryResult,
    ) -> bool:
        """Read ``block`` when it is a dictionary table; returns whether it
        was."""
        if not block.rows:
            return False

        foreign = named is None and self._foreign(block.headings)

        def candidate(index: int) -> bool:
            if named is not None:
                return self._matches(block, index, named) > 0
            return not foreign and self._owner(block, index) is not None

        roles = self._roles(block, candidate)
        if roles is None or roles.name is None or roles.description is None:
            return False
        owner = named
        if roles.table is None and owner is None:
            if foreign:
                return False
            owner = self._owner(block, roles.name)
            if owner is None:
                return False
        if roles.table is not None and not any(
            self._snapshot.table_named(cell_name(row[roles.table]) or "")
            for row in block.rows
            if roles.table < len(row)
        ):
            return False
        own = _passages(block, passages)
        result.passages.update(own)
        for row in block.rows:
            table = owner
            if roles.table is not None:
                cell = row[roles.table] if roles.table < len(row) else ""
                table = self._snapshot.table_named(cell_name(cell) or "")
                if table is None:
                    result.unmatched.append(cell.strip() or "(no table)")
                    continue
            assert table is not None
            self._row(row, roles, table, own, result)
        return True

    def _row(
        self,
        row: tuple[str, ...],
        roles: HeaderRoles,
        table: CatalogTable,
        own: dict[str, str],
        result: DictionaryResult,
    ) -> None:
        assert roles.name is not None and roles.description is not None
        cell = row[roles.name] if roles.name < len(row) else ""
        name = cell_name(cell)
        column = table.column(name) if name else None
        if column is None:
            result.unmatched.append(f"{table.name}.{name or cell.strip()}")
            return
        description = row[roles.description] if roles.description < len(row) else ""
        text, _ = redact(description.strip(), self._role_words)
        if not text:
            result.dropped["no description"] += 1
            return
        line, _ = redact(_line(row), self._role_words)
        passage = locate(line, own) or locate(text, own)
        if passage is None:
            result.dropped["quote not in its passage"] += 1
            return
        quote = line if normalised(line) in normalised(own[passage]) else text
        result.items.descriptions.append(
            DescriptionItem(
                table_id=table.id,
                column_id=column.id,
                table=table.name,
                column=column.name,
                text=text,
                citation=Citation(passage, quote),
            )
        )

    def _columns_named(self, cell: str) -> list[tuple[CatalogTable, CatalogColumn]]:
        """The system's columns ``cell`` names as ``table.column``, with
        their tables."""
        found = []
        for owner, name in _QUALIFIED.findall(_CELL_MARKUP.sub("", cell)):
            table = self._snapshot.table_named(owner)
            column = table.column(name) if table is not None else None
            if table is not None and column is not None:
                found.append((table, column))
        return found

    def _groups(
        self, block: Block, passages: Sequence[PassageRow], result: DictionaryResult
    ) -> list[DescriptionItem]:
        """The descriptions ``block`` gives when it is a table whose rows
        name the system's columns in one cell, at least
        :data:`GROUPED_SHARE` of its rows and two; its passages are then the
        dictionary's."""
        width = max((len(row) for row in block.rows), default=0)
        counts = [
            sum(1 for row in block.rows if i < len(row) and self._columns_named(row[i]))
            for i in range(width)
        ]
        if not counts:
            return []
        cell = max(range(width), key=counts.__getitem__)
        if counts[cell] < max(2, GROUPED_SHARE * len(block.rows)):
            return []
        own = _passages(block, passages)
        result.passages.update(own)
        found: list[DescriptionItem] = []
        for row in block.rows:
            named = self._columns_named(row[cell]) if cell < len(row) else []
            others = [c.strip() for i, c in enumerate(row) if i != cell and c.strip()]
            if not named or not others:
                continue
            label, *notes = others
            text, _ = redact(
                f"{label}: {' '.join(notes)}" if notes else label, self._role_words
            )
            line, _ = redact(_line(row), self._role_words)
            passage = locate(line, own)
            if passage is None:
                result.dropped["quote not in its passage"] += 1
                continue
            for table, column in named:
                result.identifiers.update((table.name, column.name))
                found.append(
                    DescriptionItem(
                        table_id=table.id,
                        column_id=column.id,
                        table=table.name,
                        column=column.name,
                        text=text,
                        citation=Citation(passage, line),
                    )
                )
        return found

    # endregion
    # region The section of a named table

    def _section(
        self,
        table: CatalogTable,
        blocks: list[Block],
        passages: Sequence[PassageRow],
        result: DictionaryResult,
    ) -> None:
        """The table's description and joins from the section under the
        heading that names it, whose passages are all the dictionary's."""
        own = _section_passages(blocks, passages)
        result.passages.update(own)
        first = next(
            (block for block in blocks if block.kind in (PARAGRAPH, TABLE)), None
        )
        if first is not None and first.kind == PARAGRAPH:
            text, _ = redact(first.text, self._role_words)
            quote = self._leading_quote(text, own)
            if quote is None:
                result.dropped["quote not in its passage"] += 1
            else:
                result.items.descriptions.append(
                    DescriptionItem(
                        table_id=table.id,
                        column_id=None,
                        table=table.name,
                        column=None,
                        text=text,
                        citation=Citation(*quote),
                    )
                )
        for block in blocks:
            if block.kind in (PARAGRAPH, LIST):
                for line in block.text.split("\n"):
                    self._join(table, line, own, result)

    def _leading_quote(self, text: str, own: dict[str, str]) -> tuple[str, str] | None:
        """``(passage id, quote)``: as many of ``text``'s first sentences as
        one passage holds."""
        sentences = _SENTENCE.split(text)
        for count in range(len(sentences), 0, -1):
            quote = " ".join(sentences[:count])
            passage = locate(quote, own)
            if passage is not None:
                return passage, quote
        return None

    def _join(
        self,
        table: CatalogTable,
        line: str,
        own: dict[str, str],
        result: DictionaryResult,
    ) -> None:
        if not _ARROW.search(line):
            return
        stated = _ITEM_MARKER.sub("", line).strip()
        parsed = _JOIN.search(stated)
        if parsed is None:
            return
        target = self._snapshot.table_named(parsed[2].split(".")[-1])
        if target is None:
            result.unmatched.append(f"join {stated}")
            return
        quote, _ = redact(stated, self._role_words)
        passage = locate(quote, own)
        if passage is None:
            result.dropped["quote not in its passage"] += 1
            return
        mine = [c.strip() for c in parsed[1].split(",") if c.strip()]
        theirs = [c.strip() for c in parsed[3].split(",") if c.strip()]
        result.items.rules.append(
            RuleItem(
                text=(
                    f"{table.name} ({', '.join(mine)}) joins "
                    f"{target.name} ({', '.join(theirs)})"
                ),
                citation=Citation(passage, quote),
                about=(
                    table.name,
                    target.name,
                    *(f"{table.name}.{c}" for c in mine),
                    *(f"{target.name}.{c}" for c in theirs),
                ),
            )
        )

    # endregion


def _heading_table(headings: tuple[str, ...], system: Snapshot) -> CatalogTable | None:
    """The table of ``system`` the last heading names, when it names one."""
    if not headings:
        return None
    found = {
        table.id: table
        for token in _IDENTIFIER.findall(headings[-1])
        if (table := system.table_named(token)) is not None
    }
    return next(iter(found.values())) if len(found) == 1 else None


def _written_as_table(token: str) -> bool:
    """Whether a word of a heading is written as a table's name: with ``_``
    or in capitals, three characters at least."""
    return "_" in token or (token.isupper() and len(token) > 2)


def _of_columns(block: Block) -> bool:
    """Whether a table's header has a column of column names."""
    roles = plain_roles(block.header)
    return roles is not None and _header_key(block.header)[roles.name] in COLUMN_WORDS


def _section_passages(
    blocks: Sequence[Block], passages: Sequence[PassageRow]
) -> dict[str, str]:
    """The texts of the passages of a section, on every page it spans."""
    one_per_page = {block.page: block for block in blocks}
    return {
        passage_id: text
        for block in one_per_page.values()
        for passage_id, text in _passages(block, passages, whole_section=True).items()
    }


def _passages(
    block: Block, passages: Sequence[PassageRow], whole_section: bool = False
) -> dict[str, str]:
    """The texts of the passages that start in ``block``, or of its whole
    section, by passage id. A passage's heading is stored with its
    identifiers replaced, so it is compared with the block's both ways."""
    heading = " > ".join(block.headings)
    headings = {heading, redact(heading)[0]}
    page = block.page or 0
    return {
        passage.passage_id: passage.text
        for passage in passages
        if passage.page == page
        and (whole_section or passage.paragraph == block.offset)
        and passage.heading in headings
    }
