# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""What a document may make a Term of (HWORKS-3744).

A Term is a concept of the organisation's or its domain's own vocabulary
that a document defines: a reader from outside would have to look it up.
The model lists what it reads as terms; code decides what it can, in this
order, and counts each refusal by its reason (:data:`REASONS`). Refused or
not, the passages stay searchable.

* **A code** (:data:`CODE`): a name of one or two characters, or one that
  another term of the document has among its codes, which stay on that
  term. What the model lists as a term's code is none when it is an
  identifier, or the abbreviation of a term that has a definition, which
  the document expands, gives as a synonym or writes in brackets after the
  name (:func:`only_codes`).
* **An identifier** (:data:`IDENTIFIER`): a name written as one (``_`` or
  ``.`` between words, no space), or in capitals the name of a table or
  column of the system or of the document's data dictionary: the
  dictionary's business (HWORKS-3942 plan D5). So is a name that holds
  one: text in backticks, a word with ``_``, or ``table.column`` of names
  the system or the dictionary has, as in ``Amounts in `unit_price```;
  and so is a term cited by a sentence about an identifier, one that
  leads with it: ```credit_limit` is the agreed credit ceiling``
  describes the column. A word that is also a column's name,
  ``Salesperson`` beside ``salesperson``, is judged as a word.
* **An abbreviation by itself** (:data:`ABBREVIATION`): two to eight
  capitals and digits. When an acronym of the document expands it, the
  expansion is the term's name and the abbreviation a synonym, unless the
  definition says no more than the expansion, which the acronym holds;
  without an acronym, no Term. A term named by an acronym's expansion has
  the abbreviation among its synonyms, and is the acronym's alone when its
  definition is that name again.
* **No definition** (:data:`NO_DEFINITION`): a definition that says no
  more than the term's own name, a synonym or a translation of it, or its
  code (:func:`~.items.defined`), or one that several terms with codes
  share, which is their list's sentence and none of theirs, or that
  several terms share and that names each (:func:`_lists`). With a code,
  the term is a row of a code list
  that names a value, a code (:data:`CODE`), whose code goes to the Term
  the list belongs to when its heading names one (:func:`owned`), and is
  left out otherwise. Without one it is a term without a definition, kept
  only as a Term of the system or of the run it names by name or synonym,
  to which it adds its synonyms.
* **A generic word** (:data:`GENERIC`), the model's judgment with its
  reason: a word any reader understands without the document. It makes no
  Term of its own. It adds its definition to the Term of the system it
  names; else it is the Term a document of the run or of the graph made
  under that name or synonym; else it is refused.

A term names a Term of the system by name, synonym or translation, or by
meaning when the words of one of its names are all words of one of the
Term's names, as Order line names Sales Order Line (:func:`by_meaning`). A
nearby meaning alone puts another thing's definition on a Term: a term
matched that way and no more is a generic word to refuse, or a Term of its
own.

A relation makes no Term. It is kept only when each end is a Term by name
or synonym (:class:`Ends`): one of the system's, one a term of the run
matched or defines, or one of the graph's that a document not extracted
again defines or a person certified or edited. Else it is refused, counted
under ``relation:`` and the end's reason: a name the document's own terms
were refused for, one of the first three rules, the model's judgment that
it is generic, or, when nothing else refuses it, that no document defines
it (:data:`UNDEFINED`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from auto_ontology.documents.items import (
    BY_MEANING,
    AcronymItem,
    RelationItem,
    Snapshot,
    Synonym,
    SystemTerm,
    TermItem,
    defined,
    name_key,
)
from auto_ontology.documents.language import LANGUAGES
from auto_ontology.documents.matching import Names

CODE = "code value"
IDENTIFIER = "identifier"
ABBREVIATION = "abbreviation"
NO_DEFINITION = "no definition"
GENERIC = "generic word"
REASONS = (CODE, IDENTIFIER, ABBREVIATION, NO_DEFINITION, GENERIC)
#: A relation refused because an end is a name a term was refused for.
REFUSED_TERM = "a refused term"
#: A relation refused because an end is only named: no rule refuses the
#: name, and no document defines it.
UNDEFINED = "a term no document defines"

#: Names of each refusal the run report keeps.
EXAMPLES = 10

_ABBREVIATION = re.compile(r"[A-Z0-9&/-]{2,8}s?")
_WORD = re.compile(r"[^\W_]+")
#: The function words of every language :mod:`.language` knows.
_FUNCTION_WORDS = frozenset(word for _, words in LANGUAGES.values() for word in words)
_WRITTEN_AS_IDENTIFIER = re.compile(r"[A-Za-z0-9]+(?:[_.][A-Za-z0-9]+)+")
_TOKEN = re.compile(r"[A-Za-z0-9_.]+")
#: The first word of a quote, in backticks or bare, after a list item's
#: marker and emphasis.
_LEADING = re.compile(r"[\s>*-]*(?:`([^`]+)`|(\S+))")


def abbreviation(name: str) -> bool:
    """Whether ``name`` is written as an abbreviation: two to eight
    capitals and digits, two capitals at least, and maybe a plural ``s``."""
    return bool(_ABBREVIATION.fullmatch(name)) and sum(c.isupper() for c in name) >= 2


@dataclass
class Refusals:
    """What the rules refused, by reason, with a few names of each."""

    counts: Counter[str] = field(default_factory=Counter)
    examples: dict[str, list[str]] = field(default_factory=dict)

    def add(self, reason: str, name: str) -> None:
        self.counts[reason] += 1
        names = self.examples.setdefault(reason, [])
        if len(names) < EXAMPLES and name not in names:
            names.append(name)

    def update(self, other: Refusals) -> None:
        self.counts.update(other.counts)
        for reason, names in other.examples.items():
            found = self.examples.setdefault(reason, [])
            found += [n for n in names if n not in found][: EXAMPLES - len(found)]


class Identifiers:
    """The names of the system's tables and columns and of those a data
    dictionary of the document gives, compared without case."""

    def __init__(self, snapshot: Snapshot, dictionary: Iterable[str] = ()) -> None:
        names: set[str] = set(dictionary)
        for table in snapshot.tables:
            names.update((table.name, *table.aliases))
            for column in table.columns:
                names.add(column.name)
                if column.source_column:
                    names.add(column.source_column)
        self._names = {name.casefold() for name in names if name}

    def __contains__(self, name: str) -> bool:
        return name.casefold() in self._names


def holds_identifier(name: str, identifiers: Identifiers) -> bool:
    """Whether ``name`` holds an identifier among its words: text in
    backticks, a word with ``_``, or ``table.column`` one part of which is
    a name the system or the dictionary has."""
    if "`" in name:
        return True
    for token in _TOKEN.findall(name):
        word = token.strip(".")
        if "_" in word and any(c.isalpha() for c in word):
            return True
        parts = word.split(".")
        if len(parts) == 2 and all(p[:1].isalpha() for p in parts):
            if any(part in identifiers for part in parts):
                return True
    return False


def about_identifier(quote: str, identifiers: Identifiers) -> bool:
    """Whether ``quote`` is a sentence about an identifier: it leads with
    one, in backticks or bare, after a list item's marker. A code in
    backticks, ``DM`` of a list of codes, is none."""
    found = _LEADING.match(quote)
    if found is None:
        return False
    ticked, bare = found.groups()
    if ticked is not None:
        return bool(_WRITTEN_AS_IDENTIFIER.fullmatch(ticked)) or (
            len(ticked) > 2 and ticked in identifiers
        )
    word = bare.rstrip(":,;")
    return holds_identifier(word, identifiers) or (
        word.isupper() and word in identifiers
    )


def _written(name: str, identifiers: Identifiers) -> str | None:
    """The reason the way ``name`` is written refuses it: a code or an
    identifier; ``None`` when it does not."""
    if len(name) <= 2:
        return CODE
    if (
        _WRITTEN_AS_IDENTIFIER.fullmatch(name)
        or (name.isupper() and name in identifiers)
        or holds_identifier(name, identifiers)
    ):
        return IDENTIFIER
    return None


def _abbreviates(code: str, term: TermItem, acronyms: dict[str, AcronymItem]) -> bool:
    """Whether ``code`` is ``term``'s own abbreviation: an acronym of the
    document expands to the term's name, the term has it as a synonym, or
    its quote writes it in brackets after the name, ``Days sales
    outstanding (DSO)``."""
    acronym = acronyms.get(code.casefold())
    if acronym is not None and name_key(_expansion(acronym)) == name_key(term.name):
        return True
    if name_key(code) in {name_key(synonym.text) for synonym in term.synonyms}:
        return True
    after_name = rf"{re.escape(term.name)}s?\s*\(\s*{re.escape(code)}\s*\)"
    quote = term.citation.quote.replace("*", "")
    return re.search(after_name, quote, re.IGNORECASE) is not None


def only_codes(
    term: TermItem, identifiers: Identifiers, acronyms: dict[str, AcronymItem]
) -> TermItem:
    """``term`` with the codes that are values of a list of codes: none that
    is an identifier (``stock_on_hand``, or longer than two characters and a
    table's or column's name) and, for a term with a definition, none that
    is its own abbreviation. A row of a code list, which has no definition
    beyond its label, keeps its code."""
    own = defined(term)
    codes = tuple(
        code
        for code in term.codes
        if not holds_identifier(code, identifiers)
        and not (len(code) > 2 and code in identifiers)
        and not (own and _abbreviates(code, term, acronyms))
    )
    return term if codes == term.codes else replace(term, codes=codes)


def _acronym(name: str, acronyms: dict[str, AcronymItem]) -> AcronymItem | None:
    return acronyms.get(name.casefold()) or acronyms.get(name.rstrip("s").casefold())


def _expansion(acronym: AcronymItem) -> str:
    """What an acronym stands for, before any comment after a comma
    (``Stock keeping unit, the code of one product``)."""
    head = acronym.expansion.split(",")[0].strip().rstrip(".")
    return head[:1].upper() + head[1:]


def _expanded(term: TermItem, acronyms: dict[str, AcronymItem]) -> TermItem | None:
    """``term`` named by what the document's acronym of its name stands
    for, the abbreviation a synonym; ``None`` when no acronym expands it or
    the definition says no more than the acronym."""
    acronym = _acronym(term.name, acronyms)
    if acronym is None:
        return None
    expansion = _expansion(acronym)
    if name_key(term.definition) in {
        name_key(acronym.expansion),
        name_key(expansion),
    }:
        return None
    synonyms = tuple(
        s for s in term.synonyms if name_key(s.text) != name_key(expansion)
    )
    if not any(name_key(s.text) == name_key(term.name) for s in synonyms):
        synonyms = (Synonym(term.name), *synonyms)
    return replace(term, name=expansion, synonyms=synonyms)


def _with_abbreviation(term: TermItem, acronym: AcronymItem) -> TermItem:
    """``term``, named by ``acronym``'s expansion, with the abbreviation
    among its synonyms."""
    if any(name_key(s.text) == name_key(acronym.name) for s in term.synonyms):
        return term
    return replace(term, synonyms=(Synonym(acronym.name), *term.synonyms))


def _lists(terms: Iterable[TermItem]) -> set[str]:
    """The definitions, folded, that several of ``terms`` share and that
    name each of them: a sentence that lists them, as ``In Swedish a pick
    wave is plockvåg and a backorder restorder``, and defines none. Two
    names of one thing may share a definition, which does not name them."""
    sharing: dict[str, list[TermItem]] = {}
    for term in terms:
        sharing.setdefault(name_key(term.definition), []).append(term)
    return {
        key
        for key, found in sharing.items()
        if key
        and len({name_key(term.name) for term in found}) > 1
        and all(
            any(
                content_words(name) and content_words(name) <= content_words(key)
                for name in (term.name, *(s.text for s in term.synonyms))
            )
            for term in found
        )
    }


def screen(
    terms: Sequence[TermItem],
    acronyms: Sequence[AcronymItem],
    identifiers: Identifiers,
) -> tuple[list[TermItem], Refusals, set[str], list[TermItem]]:
    """The terms of one document code keeps before they are matched (no
    code, identifier written as one or bare abbreviation; an abbreviation
    an acronym expands renamed; one without a definition left without
    one), what it refused, the name keys refused, and the rows of code lists
    refused as codes, whose codes :func:`owned` places."""
    refusals = Refusals()
    refused: set[str] = set()
    coded: list[TermItem] = []
    by_name = {acronym.name.casefold(): acronym for acronym in acronyms}
    expansions = {name_key(_expansion(acronym)): acronym for acronym in acronyms}
    terms = [only_codes(term, identifiers, by_name) for term in terms]
    codes = {code.casefold() for term in terms for code in term.codes}
    # How many terms with codes give each definition: the model gives the
    # rows of a list the sentence that introduces it.
    given = Counter(name_key(term.definition) for term in terms if term.codes)
    lists = _lists(terms)
    kept: list[TermItem] = []
    for term in terms:
        reason = _written(term.name, identifiers)
        if reason is None and about_identifier(term.citation.quote, identifiers):
            reason = IDENTIFIER
        if reason is None and term.name.casefold() in codes:
            reason = CODE
        if reason is None and abbreviation(term.name):
            expanded = _expanded(term, by_name)
            if expanded is None:
                reason = ABBREVIATION
            else:
                term = expanded
        if reason is None and name_key(term.name) in expansions:
            if name_key(term.definition) == name_key(term.name):
                reason = ABBREVIATION
            else:
                term = _with_abbreviation(term, expansions[name_key(term.name)])
        shared = name_key(term.definition)
        if reason is None and (
            not defined(term) or (term.codes and given[shared] > 1) or shared in lists
        ):
            if term.codes:
                reason = CODE
                coded.append(term)
            else:
                term = replace(term, definition="")
        if reason is None:
            kept.append(term)
        else:
            refusals.add(reason, term.name)
            refused.add(name_key(term.name))
    return kept, refusals, refused, coded


def content_words(name: str) -> frozenset[str]:
    """The words of ``name`` that are no function word, folded, each
    without a plural ``s``."""
    return frozenset(
        name_key(word)
        for word in _WORD.findall(name_key(name))
        if word not in _FUNCTION_WORDS
    )


def names_it(term: TermItem, system: SystemTerm) -> bool:
    """Whether the words of one of ``term``'s names, its own, a synonym or
    a translation, are all words of one of ``system``'s names."""
    theirs = [content_words(name) for name in (system.name, *system.synonyms)]
    for name in (term.name, *(s.text for s in term.synonyms)):
        mine = content_words(name)
        if mine and any(mine <= words for words in theirs):
            return True
    return False


def by_meaning(
    terms: Sequence[TermItem], system: Sequence[SystemTerm]
) -> list[TermItem]:
    """``terms`` as :mod:`.matching` matched them, but for a term matched by
    meaning to a Term it does not name (:func:`names_it`), which is then
    matched to nothing: a generic word for :func:`settle` to decide, any
    other term a Term of its own."""
    terms_by_id = {term.id: term for term in system}
    out: list[TermItem] = []
    for term in terms:
        found = terms_by_id.get(term.match or "")
        if (
            term.matched_by == BY_MEANING
            and found is not None
            and not names_it(term, found)
        ):
            term = replace(term, match=None, matched_by=None)
        out.append(term)
    return out


@dataclass
class Ends:
    """Which Term a name is, by name or synonym: one of the system's
    (``system``), the system's one a term of the run matched (``matched``,
    to its id), or one the run's documents define or the graph states
    (``named``, to its name). A term of the run that matched nothing and
    is generic or has no definition names none, and a name that terms of
    the run matched to two Terms names neither, as in
    :func:`~.matching.by_the_run`."""

    system: Names
    matched: dict[str, str] = field(default_factory=dict)
    named: dict[str, str] = field(default_factory=dict)

    @classmethod
    def of(
        cls,
        snapshot: Snapshot,
        terms: Iterable[TermItem],
        rewritten: Collection[str] = (),
    ) -> Ends:
        """The ends ``terms`` and ``snapshot`` give, of which a Term only
        documents of the run define is stated still unless the run writes
        each of them (``rewritten``, ids): one it leaves as it was keeps
        its last extraction."""
        ends = cls(Names(snapshot.terms))
        matched: dict[str, set[str]] = {}
        for term in terms:
            if term.match is None and (term.generic or not term.definition):
                continue
            for name in (term.name, *(s.text for s in term.synonyms)):
                if term.match is not None:
                    matched.setdefault(name_key(name), set()).add(term.match)
                else:
                    ends.named.setdefault(name_key(name), term.name)
        ends.matched = {key: ids.pop() for key, ids in matched.items() if len(ids) == 1}
        stated = [
            *snapshot.stated,
            *(
                term
                for term, definers in snapshot.pending_stated
                if not set(definers) <= set(rewritten)
            ),
        ]
        for term in stated:
            for name in (term.name, *term.synonyms):
                ends.named.setdefault(name_key(name), term.name)
        return ends

    def known(self, name: str) -> bool:
        return bool(
            self.system.by_name(name)
            or self.system.by_synonym(name)
            or name_key(name) in self.matched
            or name_key(name) in self.named
        )

    def named_as(self, term: TermItem) -> str | None:
        """The name of a Term of the run or the graph ``term`` is, by its
        name or a synonym."""
        for name in (term.name, *(s.text for s in term.synonyms)):
            found = self.named.get(name_key(name))
            if found is not None:
                return found
        return None


def settle(
    terms: Sequence[TermItem], ends: Ends
) -> tuple[list[TermItem], Refusals, set[str]]:
    """The matched terms of one document as the run keeps them: a generic
    one, or one without a definition, that matched no Term of the system is
    refused unless it is a Term of the run or the graph, whose name it then
    takes. A term without a definition refused leaves its name free to be a
    relation's end."""
    refusals = Refusals()
    refused: set[str] = set()
    kept: list[TermItem] = []
    for term in terms:
        if term.match is None and (term.generic or not term.definition):
            found = ends.named_as(term)
            if found is None:
                refusals.add(GENERIC if term.generic else NO_DEFINITION, term.name)
                if term.generic:
                    refused.add(name_key(term.name))
                continue
            term = replace(term, name=found)
        kept.append(term)
    return kept, refusals, refused


_NUMBERING = re.compile(r"^\d+(?:\.\d+)*\.?\s+")


def owned(
    terms: Sequence[TermItem],
    coded: Sequence[TermItem],
    lists: Mapping[str, str],
    ends: Ends,
) -> list[TermItem]:
    """``terms``, one document's, with the codes of its code lists' rows
    ``coded``: a list belongs to the Term its heading names (``lists``,
    passage id to heading), one of the system's or of the run's or the
    graph's, by name or synonym, which a term of the document stands for
    or, failing that, a term without a definition added for it. The codes
    of a list no Term is are left out."""
    out = list(terms)
    for row in coded:
        heading = _NUMBERING.sub("", lists.get(row.citation.passage_id, "")).strip()
        if not heading:
            continue
        match = (
            ends.system.by_name(heading)
            or ends.system.by_synonym(heading)
            or ends.matched.get(name_key(heading))
        )
        name = ends.named.get(name_key(heading))
        if match is None and name is None:
            continue
        index = next(
            (
                i
                for i, term in enumerate(out)
                if (term.match == match if match else term.match is None)
                and (match or name_key(term.name) == name_key(name or ""))
            ),
            None,
        )
        if index is None:
            out.append(TermItem(name or heading, "", (), row.citation, match=match))
            index = len(out) - 1
        owner = out[index]
        out[index] = replace(owner, codes=tuple(dict.fromkeys(owner.codes + row.codes)))
    return out


def relations(
    found: Sequence[RelationItem],
    acronyms: Sequence[AcronymItem],
    identifiers: Identifiers,
    ends: Ends,
    refused: set[str],
) -> tuple[list[RelationItem], Refusals]:
    """The relations of one document whose ends both are Terms
    (:meth:`Ends.known`), an abbreviation an acronym expands named by its
    expansion, and what was refused, by the reason of the first end that
    is none."""
    refusals = Refusals()
    by_name = {acronym.name.casefold(): acronym for acronym in acronyms}
    kept: list[RelationItem] = []
    for relation in found:
        named: list[str] = []
        why: str | None = None
        for end in (relation.source, relation.target):
            if not ends.known(end) and abbreviation(end):
                acronym = _acronym(end, by_name)
                end = _expansion(acronym) if acronym is not None else end
            if ends.known(end):
                named.append(end)
                continue
            if name_key(end) in refused:
                why = REFUSED_TERM
            elif (reason := _written(end, identifiers)) is not None:
                why = reason
            elif abbreviation(end):
                why = ABBREVIATION
            elif name_key(end) in {name_key(e) for e in relation.generic_ends}:
                why = GENERIC
            else:
                why = UNDEFINED
            break
        if why is None:
            kept.append(replace(relation, source=named[0], target=named[1]))
        else:
            refusals.add(
                f"relation: {why}",
                f"{relation.source} {relation.kind} {relation.target}",
            )
    return kept, refusals
