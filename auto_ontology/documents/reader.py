# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Read a file into a :class:`~auto_ontology.documents.model.ReadDocument`
(HWORKS-3942 plan D1).

* PDF: each page's text layer (pypdf), in paragraphs, under the heading path
  of the outline entries at or before the page. A page with less than
  :data:`MIN_PAGE_TEXT` characters that draws an image is a page without
  text, which only a scan reads; one that draws nothing is blank. A PDF
  encrypted with a password other than the empty one is refused.
* DOCX (python-docx): headings by their ``Heading <n>`` and ``Title``
  styles, paragraphs, lists (numbered ones numbered as Word shows them when
  each list starts at 1) and tables, in body order; headers, footers and text
  boxes are not read.
* XLSX (openpyxl, read-only, cached values): each sheet a table whose first
  non-empty row is the header, its columns trimmed to the ones that hold a
  value.
* Markdown: ATX and setext headings, paragraphs, lists, pipe tables and
  fenced code; HTML comments and lines of bare HTML tags are dropped.
* Plain text: paragraphs between blank lines.

:func:`read` raises :class:`~auto_ontology.documents.model.DocumentError` for
one file that cannot be read; nothing else escapes it for a broken file.
"""

from __future__ import annotations

import datetime
import hashlib
import io
import re
from collections.abc import Iterator
from pathlib import PurePosixPath
from typing import Any

from auto_ontology.documents.model import (
    CODE,
    LIST,
    PARAGRAPH,
    TABLE,
    Block,
    DocumentError,
    ReadDocument,
    UnreadPage,
)

#: The largest file read, in bytes. Larger files are refused before they are
#: parsed.
MAX_BYTES = 64 * 1024 * 1024
#: A PDF page with fewer characters of text than this has no text layer
#: worth reading, such as a scanned page with a stamped page number.
MIN_PAGE_TEXT = 40

FORMATS = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
}

_SPACES = re.compile(r"[ \t ]+")
_BLANK = re.compile(r"\n\s*\n")


def format_of(name: str) -> str | None:
    """The format of a file named ``name``, ``None`` for one not read."""
    return FORMATS.get(PurePosixPath(name).suffix.lower())


def read(name: str, data: bytes, *, max_bytes: int = MAX_BYTES) -> ReadDocument:
    """The file ``name`` holding ``data``, read by its format.

    Raises :class:`DocumentError` for a format the reader does not take, a
    file larger than ``max_bytes``, an encrypted PDF and a file its parser
    cannot read.
    """
    found = format_of(name)
    if found is None:
        raise DocumentError(f"{PurePosixPath(name).suffix or 'no suffix'} is not read")
    if len(data) > max_bytes:
        raise DocumentError(
            f"the file has {len(data)} bytes, more than the {max_bytes} read"
        )
    reader = {
        "pdf": _pdf,
        "docx": _docx,
        "xlsx": _xlsx,
        "markdown": _markdown,
        "text": _text,
    }[found]
    try:
        return reader(data)
    except DocumentError:
        raise
    except Exception as error:
        raise DocumentError(
            f"the {found} file cannot be read: {type(error).__name__}: {error}"
        ) from error


def _clean(text: str) -> str:
    """``text`` with runs of spaces made one, lines trimmed, and a word
    hyphenated across a line break joined."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(\w)-\n([a-zåäöæø])", r"\1\2", text)
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def paragraphs(text: str) -> list[str]:
    """``text``'s paragraphs, split at blank lines, each cleaned."""
    return [part for part in (_clean(p) for p in _BLANK.split(text)) if part]


#: A line that may be a heading: short and not ended like a sentence.
_TITLE = re.compile(r"^.{1,60}(?<![.,;:!?])$")


def page_paragraphs(text: str) -> list[str]:
    """A PDF page's paragraphs: :func:`paragraphs`, each also split before
    a line that looks like a heading, short and unpunctuated, after a line
    that ends a sentence or looks like a heading itself. A page's text layer
    seldom has blank lines, and this gives the splitter places to cut
    between a glossary's entries rather than inside one."""
    found: list[str] = []
    for paragraph in paragraphs(text):
        lines = paragraph.split("\n")
        current = [lines[0]]
        for line in lines[1:]:
            before = current[-1]
            if _TITLE.match(line) and (
                before.endswith((".", "!", "?", ":")) or _TITLE.match(before)
            ):
                found.append("\n".join(current))
                current = [line]
            else:
                current.append(line)
        found.append("\n".join(current))
    return found


# region PDF


def _outline(reader: Any) -> dict[int, tuple[str, ...]]:
    """1-based page to the heading path of the last outline entry that
    starts on it, for the pages where one starts. An outline that cannot be
    read gives none."""
    starts: list[tuple[int, int, tuple[str, ...]]] = []

    def walk(items: list[Any], path: tuple[str, ...]) -> None:
        previous: tuple[str, ...] | None = None
        for item in items:
            if isinstance(item, list):
                if previous is not None:
                    walk(item, previous)
                continue
            title = _clean(str(getattr(item, "title", "") or "")).replace("\n", " ")
            previous = (*path, title) if title else path
            try:
                number = reader.get_destination_page_number(item)
            except Exception:
                continue
            if number is not None and number >= 0:
                starts.append((number + 1, len(starts), previous))

    try:
        walk(list(reader.outline or []), ())
    except Exception:
        return {}
    found: dict[int, tuple[str, ...]] = {}
    for page, _order, path in sorted(starts):
        found[page] = path
    return found


def page_hash(page: Any) -> str:
    """The SHA-256 of what a pypdf ``page`` draws: its media box and
    rotation, its content streams decoded, and the decoded data of each
    image and form it uses, by name, forms followed into their own content
    and resources. A tool that rewrites the file around the page, compressed
    another way or with other object numbers, leaves it alone; one that
    re-encodes the page's images or rewrites its drawing operators changes
    it (HWORKS-3942 P0, H12)."""
    digest = hashlib.sha256()
    digest.update(repr([float(value) for value in page.mediabox]).encode())
    digest.update(str(page.rotation or 0).encode())
    contents = page.get_contents()
    digest.update(contents.get_data() if contents is not None else b"")
    _hash_resources(page.get("/Resources"), digest, set())
    return digest.hexdigest()


def _hash_resources(resources: Any, digest: Any, seen: set[int]) -> None:
    resources = resources.get_object() if resources is not None else None
    if not resources or "/XObject" not in resources:
        return
    objects = resources["/XObject"].get_object()
    for name in sorted(objects):
        reference = objects.raw_get(name)
        number = getattr(reference, "idnum", None)
        target = objects[name].get_object()
        digest.update(str(name).encode())
        if number is not None and number in seen:
            continue
        if number is not None:
            seen.add(number)
        digest.update(target.get_data())
        if target.get("/Subtype") == "/Form":
            _hash_resources(target.get("/Resources"), digest, seen)


def _draws_image(page: Any) -> bool:
    try:
        return len(page.images) > 0
    except Exception:
        # An image the parser cannot list is still an image on the page.
        return True


def _pdf(data: bytes) -> ReadDocument:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            opened = reader.decrypt("")
        except Exception as error:
            raise DocumentError(f"the PDF is encrypted: {error}") from error
        if not opened:
            raise DocumentError("the PDF is encrypted with a password")
    pages = list(reader.pages)
    starts = _outline(reader)
    headings: tuple[str, ...] = ()
    blocks: list[Block] = []
    unread: list[UnreadPage] = []
    for number, page in enumerate(pages, start=1):
        headings = starts.get(number, headings)
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        found = page_paragraphs(text)
        if sum(len(part) for part in found) < MIN_PAGE_TEXT:
            if _draws_image(page):
                unread.append(UnreadPage(number, page_hash(page), headings))
            continue
        blocks.extend(
            Block(PARAGRAPH, part, headings, page=number, offset=offset)
            for offset, part in enumerate(found)
        )
    return ReadDocument("pdf", tuple(blocks), len(pages), tuple(unread))


# endregion
# region DOCX


def _style(paragraph: Any) -> str:
    try:
        return str(paragraph.style.name or "")
    except Exception:
        return ""


def _heading_level(style: str) -> int | None:
    if style == "Title":
        return 0
    found = re.fullmatch(r"Heading (\d)", style)
    return int(found[1]) if found else None


def _list_marker(paragraph: Any, style: str) -> str | None:
    """``number`` for a numbered list item, ``bullet`` for another list
    item, ``None`` for a paragraph."""
    properties = paragraph._p.pPr
    numbered = properties is not None and properties.numPr is not None
    if style.startswith("List Number"):
        return "number"
    if style.startswith("List") or numbered:
        return "bullet"
    return None


def _cells(row: Any) -> tuple[str, ...]:
    """A row's cells, a cell merged across columns once."""
    values: list[str] = []
    seen: set[int] = set()
    for cell in row.cells:
        if id(cell._tc) in seen:
            continue
        seen.add(id(cell._tc))
        values.append(_clean(cell.text).replace("\n", " "))
    return tuple(values)


def _docx(data: bytes) -> ReadDocument:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(io.BytesIO(data))
    blocks: list[Block] = []
    path: list[tuple[int, str]] = []
    items: list[str] = []
    number = 0

    def headings() -> tuple[str, ...]:
        return tuple(title for _, title in path)

    def flush() -> None:
        nonlocal number
        if items:
            blocks.append(Block(LIST, "\n".join(items), headings(), offset=len(blocks)))
            items.clear()
        number = 0

    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "tbl":
            flush()
            rows = [_cells(row) for row in Table(child, document).rows]
            rows = [row for row in rows if any(row)]
            if rows:
                blocks.append(
                    Block(
                        TABLE,
                        headings=headings(),
                        offset=len(blocks),
                        header=rows[0],
                        rows=tuple(rows[1:]),
                    )
                )
            continue
        if tag != "p":
            continue
        paragraph = Paragraph(child, document)
        text = _clean(paragraph.text).replace("\n", " ")
        if not text:
            continue
        style = _style(paragraph)
        level = _heading_level(style)
        if level is not None:
            flush()
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, text))
            continue
        marker = _list_marker(paragraph, style)
        if marker is None:
            flush()
            blocks.append(Block(PARAGRAPH, text, headings(), offset=len(blocks)))
            continue
        if marker == "number":
            number += 1
            items.append(f"{number}. {text}")
        else:
            items.append(f"- {text}")
    flush()
    return ReadDocument("docx", tuple(blocks))


# endregion
# region XLSX


def _value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime.datetime) and value.time() == datetime.time():
        return value.date().isoformat()
    if isinstance(value, datetime.date | datetime.datetime | datetime.time):
        return value.isoformat()
    return _clean(str(value)).replace("\n", " ")


def _xlsx(data: bytes) -> ReadDocument:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    blocks: list[Block] = []
    try:
        for sheet in workbook.worksheets:
            found: list[tuple[int, list[str]]] = []
            for number, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                values = [_value(value) for value in row]
                if any(values):
                    found.append((number, values))
            if not found:
                continue
            used = [i for _, values in found for i, value in enumerate(values) if value]
            first, last = min(used), max(used)
            width = last - first + 1

            def cut(values: list[str]) -> tuple[str, ...]:
                kept = values[first : last + 1]
                return tuple(kept + [""] * (width - len(kept)))

            blocks.append(
                Block(
                    TABLE,
                    headings=(sheet.title,),
                    sheet=sheet.title,
                    offset=len(blocks),
                    header=cut(found[0][1]),
                    rows=tuple(cut(values) for _, values in found[1:]),
                    row_numbers=tuple(number for number, _ in found[1:]),
                    columns=(get_column_letter(first + 1), get_column_letter(last + 1)),
                )
            )
    finally:
        workbook.close()
    return ReadDocument("xlsx", tuple(blocks))


# endregion
# region Markdown and text


def decode(data: bytes) -> str:
    """``data`` as text: UTF-8 (with or without its mark), UTF-16 by its
    mark, else the encoding charset-normalizer finds, else Latin-1."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    from charset_normalizer import from_bytes

    best = from_bytes(data).best()
    return str(best) if best is not None else data.decode("latin-1")


_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_ATX = re.compile(r"^\s{0,3}(#{1,6})(?:\s+(.*?))?\s*#*\s*$")
_SETEXT = re.compile(r"^\s{0,3}(=+|-+)\s*$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])\s+")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_TAG_LINE = re.compile(r"^\s*(<[^>]+>\s*)+$")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def _row(line: str) -> tuple[str, ...]:
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return tuple(
        cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", body)
    )


def _markdown_blocks(text: str) -> Iterator[tuple[str, Any]]:
    """``("heading", (level, title))``, ``(kind, text)`` and
    ``("table", (header, rows))`` in order."""
    lines = _COMMENT.sub("", text).replace("\r\n", "\n").split("\n")
    paragraph: list[str] = []
    items: list[str] = []
    index = 0

    def ended() -> Iterator[tuple[str, Any]]:
        if paragraph:
            yield PARAGRAPH, " ".join(paragraph)
            paragraph.clear()
        if items:
            yield LIST, "\n".join(items)
            items.clear()

    while index < len(lines):
        line = lines[index]
        fence = _FENCE.match(line)
        if fence:
            yield from ended()
            marker = fence[1]
            body = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith(marker):
                body.append(lines[index])
                index += 1
            index += 1
            if any(part.strip() for part in body):
                yield CODE, "\n".join(body).strip("\n")
            continue
        heading = _ATX.match(line)
        if heading:
            yield from ended()
            yield "heading", (len(heading[1]), _clean(heading[2] or ""))
            index += 1
            continue
        if paragraph and len(paragraph) == 1 and not items and _SETEXT.match(line):
            title = paragraph.pop()
            yield "heading", (1 if line.strip().startswith("=") else 2, title)
            index += 1
            continue
        if (
            line.strip().startswith("|")
            and index + 1 < len(lines)
            and _TABLE_RULE.match(lines[index + 1])
        ):
            yield from ended()
            header = _row(line)
            index += 2
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(_row(lines[index]))
                index += 1
            yield TABLE, (header, tuple(rows))
            continue
        stripped = line.strip()
        if not stripped or _TAG_LINE.match(line):
            yield from ended()
        elif _ITEM.match(line):
            if paragraph:
                yield PARAGRAPH, " ".join(paragraph)
                paragraph.clear()
            items.append(_SPACES.sub(" ", stripped))
        elif items and line[:1].isspace():
            items[-1] += " " + _SPACES.sub(" ", stripped)
        elif items:
            yield LIST, "\n".join(items)
            items.clear()
            paragraph.append(_SPACES.sub(" ", stripped))
        else:
            paragraph.append(_SPACES.sub(" ", stripped))
        index += 1
    yield from ended()


def _markdown(data: bytes) -> ReadDocument:
    blocks: list[Block] = []
    path: list[tuple[int, str]] = []
    for kind, value in _markdown_blocks(decode(data)):
        headings = tuple(title for _, title in path)
        if kind == "heading":
            level, title = value
            while path and path[-1][0] >= level:
                path.pop()
            if title:
                path.append((level, title))
        elif kind == TABLE:
            header, rows = value
            blocks.append(
                Block(
                    TABLE,
                    headings=headings,
                    offset=len(blocks),
                    header=header,
                    rows=rows,
                )
            )
        else:
            blocks.append(Block(kind, value, headings, offset=len(blocks)))
    return ReadDocument("markdown", tuple(blocks))


def _text(data: bytes) -> ReadDocument:
    return ReadDocument(
        "text",
        tuple(
            Block(PARAGRAPH, part, offset=offset)
            for offset, part in enumerate(paragraphs(decode(data)))
        ),
    )


# endregion
