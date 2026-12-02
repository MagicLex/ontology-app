# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""An answer that cites the documents (HWORKS-3942 plan D8): its statements,
their check against what was offered, its text with numbered citations, and
the passages it rests on as the answer's sources record them.

An answer is a list of :class:`CitedStatement`: a statement from the data
rests on the query, one from a document cites the offered passages that
state it, by number, the sentences of them it rests on, as ``3.2``, and may
name the offered statements of documents it rests on, by label, whose
passages it then cites too. A statement that says what the documents do not
state (``stated`` false, the writer's word for it in any language) cites
nothing. :func:`check` says why a reply cannot stand, or nothing: every
number is an offered passage, every label an offered statement, and every
stated statement from a document cites one. :func:`compose` numbers the
cited passages in the order the answer first cites them, each with a quote
of at most :data:`QUOTE_CHARS` characters taken from the passage as stored:
the sentences the statement points at, or else those that share the most
words with it and the statements of documents it names (:func:`excerpt`).
The writer never writes a quote, so a statement in another language than
its passage still shows the passage's own words.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from auto_ontology.documents.quotes import normalised
from auto_ontology.retrieval.semantic_chat.documents import (
    Offered,
    OfferedItem,
    OfferedPassage,
    sentences,
)
from auto_ontology.utils.llm_invoke import StrictLLMOutputModel

DATA = "data"
DOCUMENT = "document"
SOURCES = (DATA, DOCUMENT)
#: Characters of the quote an answer's source shows, at most: a sentence or
#: two of a passage, which holds up to about 1,000.
QUOTE_CHARS = 300
#: A passage's or a sentence's number or a statement's label written into a
#: statement's text, where it would name the offered numbering, not the
#: answer's.
_REFERENCE = re.compile(
    r"\[\d+\]|\(\d+\.\d+\)|\bI\d+\b|\b(?:passages?|items?) \d+\b", re.I
)
_POINTER = re.compile(r"\s*[\[(]?(\d+)\.(\d+)[\])]?\s*")
#: A word an excerpt is chosen by: a number, or three letters or digits at
#: least. A number and a name read the same in another language.
_WORD = re.compile(r"\d+|[^\W_]{3,}")


class CitedStatement(StrictLLMOutputModel):
    """One or two sentences of an answer and what they rest on."""

    text: str
    #: ``data`` or ``document``.
    source: str
    #: False for a statement that says what the documents do not state,
    #: which cites nothing whatever it lists.
    stated: bool
    #: Numbers of the offered passages that state it.
    passages: list[int]
    #: The sentences of those passages it rests on, as ``3.2``: passage 3,
    #: its second sentence.
    sentences: list[str]
    #: Labels (``I1``) of the offered statements of documents it rests on.
    items: list[str]


class CitedAnswer(StrictLLMOutputModel):
    """The statements of an answer that composes a query's result and the
    documents."""

    statements: list[CitedStatement]


def states_nothing(statements: Sequence[CitedStatement]) -> bool:
    """Whether every statement of a reply from the documents says what they
    do not state: an answer that is no answer from them."""
    return not any(statement.stated for statement in statements)


def _pointed(statement: CitedStatement, offered: Offered) -> dict[int, list[int]]:
    """The sentences ``statement`` points at, by passage number: each an
    offered passage's sentence, 1-based; a pointer to anything else is left
    out, since it only chooses a quote."""
    found: dict[int, list[int]] = {}
    for pointer in statement.sentences if statement.stated else ():
        matched = _POINTER.fullmatch(pointer)
        if matched is None:
            continue
        number, index = int(matched.group(1)), int(matched.group(2))
        passage = offered.passage(number)
        if passage is not None and 1 <= index <= len(sentences(passage.text)):
            found.setdefault(number, []).append(index)
    return found


def _cited(statement: CitedStatement, offered: Offered) -> list[int]:
    """The passage numbers ``statement`` cites, its sentences' and its
    items' included, in order; none for one that is not ``stated``."""
    if not statement.stated:
        return []
    numbers = [*statement.passages, *_pointed(statement, offered)]
    for label in statement.items:
        item = offered.item(label)
        if item is not None:
            numbers += item.passages
    return list(dict.fromkeys(numbers))


def check(
    statements: Sequence[CitedStatement],
    offered: Offered,
    *,
    data: bool,
    refused: bool = False,
) -> str | None:
    """Why ``statements`` cannot stand as an answer from ``offered``, worded
    to end a sentence; ``None`` when they can. With ``data`` the answer also
    states what the query's result says, or when the query was ``refused``
    which part of the question the data could not answer, in one statement
    at least; without, every statement is from the documents."""
    if not statements:
        return "it has no statement"
    numbers = [p.number for p in offered.passages]
    for position, statement in enumerate(statements, start=1):
        where = f"statement {position}"
        if statement.source not in SOURCES:
            return f"{where} has source {statement.source!r}, not data or document"
        if statement.source == DATA and not data:
            return f"{where} is from the data, and no query was run"
        if found := _REFERENCE.search(statement.text):
            return (
                f"{where} writes {found.group(0)!r} in its text; cite passages and "
                "statements in passages and items only"
            )
        if not statement.stated:
            continue
        unknown = [n for n in statement.passages if n not in numbers]
        if unknown:
            return (
                f"{where} cites [{unknown[0]}], which is not one of the passages "
                f"offered ([{numbers[0]}] to [{numbers[-1]}])"
            )
        strange = [label for label in statement.items if offered.item(label) is None]
        if strange:
            return f"{where} names {strange[0]}, which is not a statement offered"
        if statement.source == DOCUMENT and not _cited(statement, offered):
            return f"{where} says what a document states and cites no passage"
    if data and not any(s.source == DATA for s in statements):
        if refused:
            return (
                "it does not say which part of the question the data could not answer"
            )
        return "it does not say what the query's result is"
    return None


def _marked(text: str, numbers: Sequence[int]) -> str:
    text = text.strip()
    if not numbers:
        return text
    marks = "".join(f"[{n}]" for n in numbers)
    if text[-1:] in ".!?":
        return f"{text[:-1]} {marks}{text[-1]}"
    return f"{text} {marks}"


def link(project_id: int | None, path: str, page: int | None) -> str | None:
    """The Hopsworks file browser's link to the file at project-relative
    ``path``, at ``page`` of a PDF (plan section 7 item 13): its folder
    selected and its preview opened, where the front end can; the folder
    otherwise. Each segment and the name are percent-encoded as
    ``encodeURIComponent`` does."""
    if project_id is None or not path:
        return None
    folder, _, name = path.rpartition("/")
    segments = "/".join(quote(part, safe="-_.!~*'()") for part in folder.split("/"))
    found = f"/p/{project_id}/settings/fb/path/{segments}?file="
    found += quote(name, safe="-_.!~*'()")
    return found + (f"&page={page}" if page else "")


def _words(text: str) -> set[str]:
    return {word.casefold() for word in _WORD.findall(text)}


def _bounded(quote: str) -> str:
    """``quote``, normalised, cut after its last whole word within
    :data:`QUOTE_CHARS`."""
    quote = normalised(quote)
    if len(quote) <= QUOTE_CHARS:
        return quote
    cut = quote[: QUOTE_CHARS + 1]
    return cut[: cut.rfind(" ")] if " " in cut else cut[:QUOTE_CHARS]


def pointed(text: str, indices: Iterable[int]) -> str:
    """The sentences of ``text`` at the 1-based ``indices``: the first one
    and those right after it, while they fit :data:`QUOTE_CHARS`
    characters; the first cut after its last whole word when it alone does
    not. Words of ``text`` as :func:`~auto_ontology.documents.quotes.
    normalised` has them."""
    spans = sentences(text)
    chosen = sorted({index for index in indices if 1 <= index <= len(spans)})
    if not chosen:
        return ""
    begin, end = spans[chosen[0] - 1]
    previous = chosen[0]
    for index in chosen[1:]:
        longer = normalised(text[begin : spans[index - 1][1]])
        if index != previous + 1 or len(longer) > QUOTE_CHARS:
            break
        end, previous = spans[index - 1][1], index
    return _bounded(text[begin:end])


def excerpt(text: str, about: Iterable[str]) -> str:
    """The sentence of ``text`` that shares the most words with ``about``,
    and the next one when it shares at least half as much and both fit, at
    most :data:`QUOTE_CHARS` characters; the first sentence when none shares
    a word. A word counts less the more sentences have it, so that words as
    common as articles decide nothing in any language. The excerpt is words
    of ``text`` as :func:`~auto_ontology.documents.quotes.normalised` has
    them."""
    spans = sentences(text)
    if not spans:
        return ""
    wanted = set().union(*map(_words, about))
    words = [_words(text[begin:end]) & wanted for begin, end in spans]
    having = Counter(word for found in words for word in found)
    shared = [sum(1 / having[word] for word in found) for found in words]
    best = max(range(len(spans)), key=lambda index: (shared[index], -index))
    if best + 1 < len(spans) and 0 < shared[best] <= 2 * shared[best + 1]:
        return pointed(text, [best + 1, best + 2])
    return pointed(text, [best + 1])


def _source(
    passage: OfferedPassage,
    number: int | None,
    quote_text: str | None,
    items: Iterable[tuple[OfferedItem, str]],
    project_id: int | None,
    about: Iterable[str] = (),
) -> dict[str, Any]:
    row = passage.row
    folder = row.path.rpartition("/")[0]
    return {
        "number": number,
        "passage_id": row.passage_id,
        "document_id": row.document_id,
        "name": row.name,
        "path": row.path,
        "folder": folder,
        "page": row.page or None,
        "heading": row.heading or None,
        "sheet": row.sheet or None,
        "cell_range": row.cell_range or None,
        "quote": quote_text or excerpt(row.text, about),
        "distance": passage.distance,
        "origin": row.origin,
        "found_by": passage.found_by,
        "items": [
            {
                "kind": item.kind,
                "id": item.id,
                "name": item.name,
                "state": item.state,
                "used_for": use,
            }
            for item, use in items
        ],
        "project_id": project_id,
        "link": link(project_id, row.path, row.page or None),
    }


@dataclass(frozen=True)
class Composed:
    """An answer's text with its citations numbered, and the passages it
    rests on as :class:`~auto_ontology.server.models.SourcePassage` dicts."""

    response: str
    passages: list[dict[str, Any]]


def compose(
    statements: Sequence[CitedStatement],
    offered: Offered,
    used: Sequence[OfferedItem] = (),
) -> Composed:
    """The text of checked ``statements``, each followed by its citations
    renumbered from 1 in the order of first use, and the cited passages,
    each quoted by the sentences a statement points at in it, or else by
    :func:`excerpt` of what the statements citing it say and name, with
    the statements of documents they name; then the passages of ``used``,
    the statements the query was planned with, unnumbered when the text
    does not cite them."""
    renumber: dict[int, int] = {}
    quotes: dict[int, str] = {}
    named: dict[int, list[tuple[OfferedItem, str]]] = {}
    about: dict[int, list[str]] = {}
    texts = []
    for statement in statements:
        cited = _cited(statement, offered)
        names = [offered.item(label) for label in statement.items]
        for offered_number in cited:
            renumber.setdefault(offered_number, len(renumber) + 1)
            about.setdefault(offered_number, []).append(statement.text)
            about[offered_number] += [
                f"{item.name} {item.text}"
                for item in names
                if item is not None and offered_number in item.passages
            ]
        for offered_number, indices in _pointed(statement, offered).items():
            passage = offered.passage(offered_number)
            if passage is not None and offered_number not in quotes:
                quotes[offered_number] = pointed(passage.text, indices)
        for item in names if statement.stated else ():
            if item is not None:
                named.setdefault(item.passages[0], []).append((item, "answer"))
        texts.append(_marked(statement.text, [renumber[n] for n in cited]))
    for item in used:
        named.setdefault(item.passages[0], []).append((item, "query"))
        about.setdefault(item.passages[0], []).extend([item.name, item.text])
    sources = []
    for offered_number, number in sorted(renumber.items(), key=lambda pair: pair[1]):
        passage = offered.passage(offered_number)
        if passage is not None:
            sources.append(
                _source(
                    passage,
                    number,
                    quotes.get(offered_number),
                    _unique(named.get(offered_number, ())),
                    offered.project_id,
                    about.get(offered_number, ()),
                )
            )
    for offered_number, items in named.items():
        passage = offered.passage(offered_number)
        if offered_number not in renumber and passage is not None:
            sources.append(
                _source(
                    passage,
                    None,
                    None,
                    _unique(items),
                    offered.project_id,
                    about.get(offered_number, ()),
                )
            )
    return Composed(" ".join(text for text in texts if text), sources)


def _unique(
    items: Iterable[tuple[OfferedItem, str]],
) -> list[tuple[OfferedItem, str]]:
    found: dict[tuple[str, str], tuple[OfferedItem, str]] = {}
    for item, use in items:
        found.setdefault((item.label, use), (item, use))
    return list(found.values())


__all__ = [
    "QUOTE_CHARS",
    "CitedAnswer",
    "CitedStatement",
    "Composed",
    "check",
    "compose",
    "excerpt",
    "link",
    "pointed",
    "states_nothing",
]
