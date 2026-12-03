# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The documents job's second half before its graph write (HWORKS-3942 plan
D7): for each document whose statements are not of its current version,
the data dictionary in code (:mod:`.dictionary`), the other passages by the
model (:mod:`.extract`), the quote check, what may be a Term
(:mod:`.vocabulary`), the matching of its terms with the system's
(:mod:`.matching`), and what the graph gets of it (:mod:`.writes`).

Every document of the run is extracted and matched before any is settled,
so a term that matched no Term is the one a term of the run that did match
names as its synonym (:func:`.matching.by_the_run`), a generic word one
document defines is kept when another document of the run makes a Term of
it, and a relation's end may be a term of another document of the run.

The model calls of a run are bounded by a budget. A document is extracted
whole or not at all: one whose sections would take the run past its budget
waits for the next run, and so do the ones after it, unless it is the run's
first, which goes whatever it costs, so that a document larger than the
budget is still extracted.

A document any model call of which failed (on a section, a dictionary's
header or a match by meaning) is not written: it keeps its last extraction
and the next run extracts it again. Its terms are still the run's, for the
other documents to match and relate to, and the Terms it defines are kept
(``awaited``) for the relations the others make to them. A dictionary's
header is read before the budget is checked, so a document the budget then
leaves for the next run is incomplete too when that call failed.

A Term that only documents of the run define is stated still, for the
ends of relations, unless the run writes each of them: one that waits or
failed keeps its last extraction. A document is written but ``held``, to
be extracted again, when one of its relations needs a definition the run
does not have yet: an end is a Term only an incomplete document of the run
defines, or names no Term while a document of the run is incomplete or
waits with nothing of it in the graph. A document is held once
(:attr:`Pending.held`): the next extraction of it stands, so that one that
keeps failing holds no other for good.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from auto_ontology.documents import extract, language, vocabulary
from auto_ontology.documents.dictionary import DictionaryReader
from auto_ontology.documents.extract import Model, ask_roles
from auto_ontology.documents.items import Extraction, Snapshot, SystemTerm, TermItem
from auto_ontology.documents.matching import (
    Nearest,
    ask_confirm,
    by_the_run,
    match_terms,
)
from auto_ontology.documents.model import ReadDocument
from auto_ontology.documents.store import PassageRow
from auto_ontology.documents.vocabulary import (
    GENERIC,
    REFUSED_TERM,
    UNDEFINED,
    Ends,
    Identifiers,
    Refusals,
)
from auto_ontology.documents.writes import DocumentInfo, DocumentWrite, build

#: Model calls a run makes unless ``--extract-calls`` says.
EXTRACT_CALLS = 200

#: ``texts -> vectors``, each embedded the same way.
Embed = Callable[[list[str]], list[Sequence[float] | None]]

#: Why a relation is refused when an end names no Term, which a document
#: the run has not read whole may yet define.
_NO_TERM = tuple(f"relation: {why}" for why in (UNDEFINED, GENERIC, REFUSED_TERM))


@dataclass(frozen=True)
class Pending:
    """A document to extract: its passages as stored, in reading order, and
    the file read into blocks for its dictionary tables."""

    info: DocumentInfo
    read: ReadDocument
    passages: tuple[PassageRow, ...]
    role_words: tuple[str, ...] = ()
    #: Whether the graph holds an extraction of it, whose Terms the others
    #: relate to while it waits.
    written: bool = True
    #: Whether a recent run held it: what this run extracts of it stands.
    held: bool = False


@dataclass
class ExtractionReport:
    """What the extraction of a run did, for the run report."""

    documents: int = 0
    extracted: int = 0
    #: Document paths left for the next run by the budget.
    waiting: list[str] = field(default_factory=list)
    #: Document paths left for the next run by a failed model call, not
    #: counted as extracted.
    incomplete: list[str] = field(default_factory=list)
    #: Names of the Terms the ``incomplete`` documents define in this run,
    #: which the end of the run keeps, with what cites them, until they are
    #: written.
    awaited: list[str] = field(default_factory=list)
    #: Document paths written but left to extract again, since a relation
    #: of theirs needs a definition the run does not have yet.
    held: list[str] = field(default_factory=list)
    calls: int = 0
    failed_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    #: Items kept, by kind, before the graph write.
    items: Counter[str] = field(default_factory=Counter)
    #: Items dropped, by kind and reason.
    dropped: Counter[str] = field(default_factory=Counter)
    #: Items whose quote was in another passage of their section.
    relocated: int = 0
    #: Terms matched to the system's by name, synonym or meaning, and new.
    matched: Counter[str] = field(default_factory=Counter)
    dictionary_tables: int = 0
    dictionary_columns: int = 0
    #: Dictionary sections, the system's tables or not, and their passages,
    #: none of which the model read.
    dictionary_sections: int = 0
    dictionary_passages: int = 0
    #: Dictionary entries the system has no table or column for.
    unmatched: int = 0
    unmatched_examples: list[str] = field(default_factory=list)
    #: What the model listed that is no Term, by reason
    #: (:data:`~.vocabulary.REASONS`, and ``relation: <reason>`` for a
    #: relation an end of which is none), and a few names of each.
    refused: Counter[str] = field(default_factory=Counter)
    refused_examples: dict[str, list[str]] = field(default_factory=dict)


def nearest_by(embed: Embed, terms: Sequence[SystemTerm]) -> Nearest:
    """:data:`~.matching.Nearest` over ``terms``, embedded with ``embed`` on
    the first question, by cosine similarity."""
    vectors: list[tuple[str, list[float]]] = []

    def unit(vector: Sequence[float]) -> list[float]:
        norm = math.sqrt(sum(float(x) ** 2 for x in vector)) or 1.0
        return [float(x) / norm for x in vector]

    def nearest(text: str) -> list[tuple[str, float]]:
        if not vectors and terms:
            texts = [f"{t.name}: {t.description or ''}" for t in terms]
            vectors.extend(
                (term.id, unit(vector))
                for term, vector in zip(terms, embed(texts), strict=True)
                if vector
            )
        (asked,) = embed([text])
        if not asked or not vectors:
            return []
        question = unit(asked)
        scored = [
            (term_id, sum(a * b for a, b in zip(question, vector, strict=True)))
            for term_id, vector in vectors
        ]
        return sorted(scored, key=lambda hit: -hit[1])

    return nearest


def document_language(passages: Sequence[PassageRow]) -> str | None:
    """The language its entry gives the passages of a document, else the
    one most of their characters are in."""
    given = next((p.language for p in passages if p.language), None)
    return given or language.majority(p.text for p in passages)[0]


def _lists(document: Pending) -> dict[str, str]:
    """The heading each passage of ``document`` is under, its sheet's name
    for a workbook: the name of the list a row of a code list is in."""
    return {
        passage.passage_id: (
            passage.heading.split(" > ")[-1] if passage.heading else ""
        )
        or passage.sheet
        for passage in document.passages
    }


def _count(report: ExtractionReport, items: Extraction) -> None:
    for kind, found in (
        ("terms", items.terms),
        ("synonyms", [s for t in items.terms for s in t.synonyms]),
        ("acronyms", items.acronyms),
        ("relations", items.relations),
        ("processes", items.processes),
        ("steps", [s for p in items.processes for s in p.steps]),
        ("rules", items.rules),
        ("descriptions", items.descriptions),
    ):
        report.items[kind] += len(found)


@dataclass
class Extracted:
    """One document's items as the run keeps them."""

    document: Pending
    items: Extraction


def extract_items(
    pending: Sequence[Pending],
    snapshot: Snapshot,
    model: Model,
    *,
    budget: int = EXTRACT_CALLS,
    nearest: Nearest | None = None,
) -> tuple[list[Extracted], Ends, ExtractionReport]:
    """The items of each of ``pending`` the budget lets this run extract
    and no model call failed on, in order, as :mod:`.vocabulary` keeps
    them; the Terms their relations' ends are; and the report."""
    report = ExtractionReport(documents=len(pending))
    roles = ask_roles(model)
    confirm = ask_confirm(model)
    refusals = Refusals()
    found_items: list[
        tuple[Pending, Extraction, Identifiers, set[str], list[TermItem], bool]
    ] = []
    rest: Sequence[Pending] = ()
    for index, document in enumerate(pending):
        failed = model.usage.failed
        reader = DictionaryReader(snapshot, roles, document.role_words)
        dictionary = reader.read(document.read, document.passages)
        parts = extract.sections(document.passages, dictionary.passages)
        if index and model.usage.calls + len(parts) > budget:
            rest = pending[index:]
            if model.usage.failed != failed:
                report.incomplete.append(document.info.path)
                rest = rest[1:]
            report.waiting = [p.info.path for p in rest]
            break
        found = extract.extract(
            model,
            document.info.name,
            document.info.kinds,
            parts,
            document.role_words,
            document_language(document.passages),
        )
        items = found.items
        items.extend(dictionary.items)
        identifiers = Identifiers(snapshot, dictionary.identifiers)
        terms, screened, refused, coded = vocabulary.screen(
            items.terms, items.acronyms, identifiers
        )
        refusals.update(screened)
        matched, _ = match_terms(
            terms, snapshot.terms, nearest=nearest, confirm=confirm
        )
        items.terms = vocabulary.by_meaning(matched, snapshot.terms)
        report.dropped += found.dropped + dictionary.dropped
        report.relocated += found.relocated
        report.dictionary_tables += dictionary.tables
        report.dictionary_columns += dictionary.columns
        report.dictionary_sections += dictionary.sections
        report.dictionary_passages += len(dictionary.passages)
        report.unmatched += len(dictionary.unmatched)
        report.unmatched_examples += dictionary.unmatched[
            : max(0, 20 - len(report.unmatched_examples))
        ]
        complete = model.usage.failed == failed
        found_items.append((document, items, identifiers, refused, coded, complete))
        if complete:
            report.extracted += 1
        else:
            report.incomplete.append(document.info.path)
    run = by_the_run([items.terms for _, items, *_ in found_items])
    for (_, items, *_), terms in zip(found_items, run, strict=True):
        items.terms = terms
        report.matched.update(
            f"by_{term.matched_by}" if term.matched_by else "new" for term in terms
        )
    rewritten = {document.info.id for document, *_, done in found_items if done}
    ends = Ends.of(
        snapshot, (t for _, items, *_ in found_items for t in items.terms), rewritten
    )
    # The same without the terms of the incomplete documents.
    written = Ends.of(
        snapshot,
        (t for _, items, *_, done in found_items if done for t in items.terms),
        rewritten,
    )
    unknown = bool(report.incomplete) or any(not p.written for p in rest)
    kept: list[Extracted] = []
    awaited: set[str] = set()
    for document, items, identifiers, refused, coded, complete in found_items:
        if not complete:
            # The Terms it would make, as Ends.of names them.
            awaited.update(
                term.name
                for term in items.terms
                if term.match is None and term.definition and not term.generic
            )
            continue
        items.terms, settled, more = vocabulary.settle(items.terms, ends)
        items.terms = vocabulary.owned(items.terms, coded, _lists(document), ends)
        refusals.update(settled)
        items.relations, related = vocabulary.relations(
            items.relations, items.acronyms, identifiers, ends, refused | more
        )
        refusals.update(related)
        waits = any(
            not written.known(end)
            for relation in items.relations
            for end in (relation.source, relation.target)
        ) or (unknown and any(related.counts[why] for why in _NO_TERM))
        if waits and not document.held:
            report.held.append(document.info.path)
        _count(report, items)
        kept.append(Extracted(document, items))
    report.awaited = sorted(awaited)
    report.refused = refusals.counts
    report.refused_examples = refusals.examples
    report.calls = model.usage.calls
    report.failed_calls = model.usage.failed
    report.input_tokens = model.usage.input_tokens
    report.output_tokens = model.usage.output_tokens
    return kept, ends, report


def extract_documents(
    pending: Sequence[Pending],
    snapshot: Snapshot,
    model: Model,
    *,
    budget: int = EXTRACT_CALLS,
    nearest: Nearest | None = None,
) -> tuple[list[DocumentWrite], ExtractionReport]:
    """What the graph gets of each of ``pending`` the budget lets this run
    extract, in order, and the report."""
    kept, ends, report = extract_items(
        pending, snapshot, model, budget=budget, nearest=nearest
    )
    writes = [build(found.document.info, found.items, snapshot, ends) for found in kept]
    return writes, report
