# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Which of the system's Terms a document's term is (HWORKS-3942 plan D5).

In this order: the same name as a Term (:func:`~.items.name_key`), a name
one of them has as a synonym or a synonym one has as a name, and, failing
those, the Terms nearest by meaning to its name, synonyms and definition or
to a translation the document gives of it, of which the model says which
one, if any, is the same thing. An exact match needs no model call; the
confirming calls take up to :data:`CONFIRM_BATCH` terms each. Once every
document of a run is matched, a term that matched none is the Term that a
term of the run which did match names among its names and synonyms
(:func:`by_the_run`): the glossary's Order, which its Sales order lists as
a synonym, is the Sales Order that Sales order matched, whatever the
system's synonyms and the model say. A term that matches none becomes a
Term of its own, with source ``document``, unless it is a generic word,
which :func:`.vocabulary.settle` refuses.

The ends of a relation and what a business rule is about are names the
document writes; they are resolved to Terms by name and synonym only
(:func:`resolve`), so that "Corporate customer" is never taken for the
Customer it is a kind of.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from pydantic import Field

from auto_ontology.documents.items import (
    BY_MEANING,
    BY_NAME,
    BY_SYNONYM,
    SystemTerm,
    TermItem,
    name_key,
)
from auto_ontology.utils.llm_invoke import StrictLLMOutputModel

#: How many Terms nearest by meaning the model is shown for one term.
CANDIDATES = 3
#: The least cosine similarity of a candidate; below it the term is new
#: without asking.
FLOOR = 0.6
CONFIRM_BATCH = 25

#: ``text -> [(term id, similarity), ...]``, nearest first.
Nearest = Callable[[str], list[tuple[str, float]]]


@dataclass(frozen=True)
class Question:
    """A document term and the Terms it may be."""

    term: TermItem
    candidates: tuple[SystemTerm, ...]


#: ``questions -> the chosen Term id or None for each``.
Confirm = Callable[[Sequence[Question]], list[str | None]]


@dataclass
class MatchCounts:
    by_name: int = 0
    by_synonym: int = 0
    by_meaning: int = 0
    new: int = 0
    calls: int = 0


class Names:
    """The system's Terms by name and by synonym, under :func:`name_key`."""

    def __init__(self, terms: Sequence[SystemTerm]) -> None:
        self.by_id = {term.id: term for term in terms}
        self._names: dict[str, str] = {}
        self._synonyms: dict[str, str] = {}
        for term in sorted(terms, key=lambda t: (t.source != "semantic", t.id)):
            self._names.setdefault(name_key(term.name), term.id)
            for synonym in term.synonyms:
                self._synonyms.setdefault(name_key(synonym), term.id)

    def by_name(self, name: str) -> str | None:
        return self._names.get(name_key(name))

    def by_synonym(self, name: str) -> str | None:
        return self._synonyms.get(name_key(name))


def match_terms(
    terms: Sequence[TermItem],
    system: Sequence[SystemTerm],
    *,
    nearest: Nearest | None = None,
    confirm: Confirm | None = None,
) -> tuple[list[TermItem], MatchCounts]:
    """``terms`` with ``match`` set to the system Term each one is, or
    ``None``, and how each was decided."""
    names = Names(system)
    counts = MatchCounts()
    matched: list[TermItem] = []
    questions: list[tuple[int, Question]] = []
    for index, term in enumerate(terms):
        found = names.by_name(term.name)
        if found is not None:
            counts.by_name += 1
            matched.append(replace(term, match=found, matched_by=BY_NAME))
            continue
        found = names.by_synonym(term.name) or next(
            (
                hit
                for synonym in term.synonyms
                if (hit := names.by_name(synonym.text)) is not None
            ),
            None,
        )
        if found is not None:
            counts.by_synonym += 1
            matched.append(replace(term, match=found, matched_by=BY_SYNONYM))
            continue
        matched.append(term)
        if nearest is None or confirm is None or not term.definition:
            continue
        candidates = _candidates(term, names, nearest)
        if candidates:
            questions.append((index, Question(term, candidates)))
    for start in range(0, len(questions), CONFIRM_BATCH):
        batch = questions[start : start + CONFIRM_BATCH]
        counts.calls += 1
        answers = confirm([question for _, question in batch])
        for (index, question), chosen in zip(batch, answers, strict=False):
            if chosen in {c.id for c in question.candidates}:
                counts.by_meaning += 1
                matched[index] = replace(
                    matched[index], match=chosen, matched_by=BY_MEANING
                )
    counts.new = sum(term.match is None for term in matched)
    return matched, counts


def by_the_run(documents: Sequence[Sequence[TermItem]]) -> list[list[TermItem]]:
    """The terms of each of ``documents``, one run's, as :func:`match_terms`
    left them, but for a term that matched no Term: when its names, its
    own and its synonyms, are names or synonyms of terms of the run that
    matched one Term, and of none that matched another, it is that Term, by
    synonym. Names that point at two Terms decide nothing, in whatever
    order the term lists them."""
    found: dict[str, set[str]] = {}
    for terms in documents:
        for term in terms:
            if term.match is not None:
                for name in _names(term):
                    found.setdefault(name_key(name), set()).add(term.match)
    out: list[list[TermItem]] = []
    for terms in documents:
        kept: list[TermItem] = []
        for term in terms:
            if term.match is None:
                ids = {
                    match
                    for name in _names(term)
                    for match in found.get(name_key(name), ())
                }
                if len(ids) == 1:
                    term = replace(term, match=ids.pop(), matched_by=BY_SYNONYM)
            kept.append(term)
        out.append(kept)
    return out


def _names(term: TermItem) -> tuple[str, ...]:
    return (term.name, *(synonym.text for synonym in term.synonyms))


def _candidates(
    term: TermItem, names: Names, nearest: Nearest
) -> tuple[SystemTerm, ...]:
    """The system's Terms nearest by meaning to ``term`` (its name, synonyms
    and definition) or to a translation the document gives of it, at most
    :data:`CANDIDATES`, none below :data:`FLOOR`."""
    synonyms = ", ".join(synonym.text for synonym in term.synonyms)
    described = f"{term.name} ({synonyms})" if synonyms else term.name
    texts = [f"{described}: {term.definition}"]
    texts += [synonym.text for synonym in term.synonyms if synonym.language]
    best: dict[str, float] = {}
    for text in texts:
        for term_id, score in nearest(text)[:CANDIDATES]:
            if score >= FLOOR and term_id in names.by_id:
                best[term_id] = max(score, best.get(term_id, score))
    ranked = sorted(best, key=lambda term_id: -best[term_id])
    return tuple(names.by_id[term_id] for term_id in ranked[:CANDIDATES])


def resolve(name: str, names: Names, own: dict[str, str]) -> str | None:
    """The id of the Term ``name`` names: a system Term by name or synonym,
    else one of the document's own terms, ``own`` (name key to id)."""
    return names.by_name(name) or names.by_synonym(name) or own.get(name_key(name))


# region The model's confirmation


class _Choice(StrictLLMOutputModel):
    term: int = Field(description="The number of the document's term.")
    same_as: int | None = Field(
        description="The number of the candidate that is the same thing, or null."
    )


class _Choices(StrictLLMOutputModel):
    choices: list[_Choice]


_SYSTEM = """\
Each numbered term below is defined in a document. Under it are candidate \
terms of an organisation's data catalog. For each document term, say which \
candidate means the same thing, so that the two are one term with two \
descriptions, or null when none does. A broader term, a narrower one or a \
related one is not the same thing: "Corporate customer" is not "Customer", \
"Order line" is not "Order"."""


def ask_confirm(model: object) -> Confirm:
    """:data:`Confirm` put to a :class:`~.extract.Model`."""

    def confirm(questions: Sequence[Question]) -> list[str | None]:
        lines: list[str] = []
        for number, question in enumerate(questions, 1):
            lines.append(f"{number}. {question.term.name}: {question.term.definition}")
            for letter, candidate in enumerate(question.candidates, 1):
                described = (
                    f": {candidate.description}" if candidate.description else ""
                )
                lines.append(f"   candidate {letter}. {candidate.name}{described}")
        answer = model.ask(_SYSTEM, "\n".join(lines), _Choices)  # type: ignore[attr-defined]
        chosen: list[str | None] = [None] * len(questions)
        for choice in answer.choices if answer is not None else []:
            if not 1 <= choice.term <= len(questions) or choice.same_as is None:
                continue
            candidates = questions[choice.term - 1].candidates
            if 1 <= choice.same_as <= len(candidates):
                chosen[choice.term - 1] = candidates[choice.same_as - 1].id
        return chosen

    return confirm


# endregion
