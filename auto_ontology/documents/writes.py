# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""One document's extraction as the graph writes it (HWORKS-3942 plan D5):
nodes, relationships and additions, each with its id and citation, which
:func:`auto_ontology.dal.documents.write_document` applies.

* A term the system has (``match``) is an addition to that Term: its
  definition, its synonyms, the document's name for it when that is none of
  the Term's names, and its codes; one per term, so several terms of a
  document matched to one Term each keep theirs. Any other term is a Term
  of its own, source ``document``, shared by every document that defines
  it.
* A relation's ends are Terms by name or synonym: the system's, the
  document's own terms, and those the run's other documents define or the
  graph states (:class:`~.vocabulary.Ends`), which the relation then cites
  too. A relation makes no Term: one with an end that is none of them is
  left out.
* A process has its steps (``HAS_STEP``, and ``NEXT`` from each to the
  following one), a role performs a step (``PERFORMS``), a step uses a
  system (``USES``), and a system named as a data source of the system is
  the same as its schema (``SAME_AS``).
* A business rule is ``ABOUT`` the tables, ``table.column`` columns and
  Terms it names that the system has; a name it has not is left out.
* A dictionary's description is an addition to its table or column.

Terms, roles, systems and acronyms are shared by the documents that name
them; processes, steps and business rules are a document's own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from auto_ontology.documents import items as i
from auto_ontology.documents.items import (
    Citation,
    Extraction,
    Snapshot,
    Synonym,
    name_key,
)
from auto_ontology.documents.matching import Names, resolve
from auto_ontology.documents.vocabulary import Ends

TERM = "Term"
ACRONYM = "Acronym"
ROLE = "Role"
SYSTEM = "System"
PROCESS = "Process"
STEP = "Step"
BUSINESS_RULE = "BusinessRule"
TABLE = "Table"
COLUMN = "Column"
SCHEMA = "Schema"
#: The labels of what documents share, cited by each.
SHARED = (TERM, ACRONYM, ROLE, SYSTEM)
#: The labels of what is one document's own.
OWN = (PROCESS, STEP, BUSINESS_RULE)

HAS_STEP = "HAS_STEP"
NEXT = "NEXT"
PERFORMS = "PERFORMS"
USES = "USES"
ABOUT = "ABOUT"
SAME_AS = "SAME_AS"
#: Relationships that follow a process's steps, with no review of their own.
STRUCTURE = (HAS_STEP, NEXT)


@dataclass(frozen=True)
class Node:
    label: str
    id: str
    values: dict[str, Any]
    citation: Citation


@dataclass(frozen=True)
class Link:
    kind: str
    id: str
    source: tuple[str, str]
    target: tuple[str, str]
    citation: Citation | None
    values: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Addition:
    """What a document adds to a node it did not make: a Term's definition,
    synonyms and codes, a table's or a column's description. Of a Term,
    ``matched_by`` is how the document's term was found to be it."""

    label: str
    node_id: str
    id: str
    text: str | None
    citation: Citation
    synonyms: tuple[Synonym, ...] = ()
    codes: tuple[str, ...] = ()
    matched_by: str | None = None


@dataclass(frozen=True)
class DocumentInfo:
    """``extraction_key`` is the key of the passages the statements are
    taken from (:func:`auto_ontology.jobs.documents.extraction_key`); the
    content hash stands for it when it is empty."""

    id: str
    path: str
    name: str
    kinds: tuple[str, ...]
    content_hash: str
    extraction_key: str = ""


@dataclass
class DocumentWrite:
    document: DocumentInfo
    nodes: list[Node] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    additions: list[Addition] = field(default_factory=list)

    def node(self, node: Node) -> tuple[str, str]:
        if not any(n.label == node.label and n.id == node.id for n in self.nodes):
            self.nodes.append(node)
        return node.label, node.id

    def link(self, link: Link) -> None:
        if not any(existing.id == link.id for existing in self.links):
            self.links.append(link)


def _synonyms(synonyms: tuple[Synonym, ...]) -> dict[str, Any]:
    return {
        "synonyms": [s.text for s in synonyms],
        "synonym_languages": {s.text: s.language for s in synonyms if s.language},
    }


def _named(term: i.TermItem, names: Names) -> tuple[Synonym, ...]:
    """The synonyms a matched term adds to its Term: the document's name
    for it first, when it is not the Term's name, then the document's
    synonyms. The Term's synonyms are no reason to leave the name out: they
    hold what the document added before, which goes unless it adds it
    again."""
    matched = names.by_id.get(term.match or "")
    if matched is not None and name_key(term.name) == name_key(matched.name):
        return term.synonyms
    return (Synonym(term.name), *term.synonyms)


def build(
    document: DocumentInfo,
    extraction: Extraction,
    snapshot: Snapshot,
    ends: Ends | None = None,
) -> DocumentWrite:
    """What the graph gets of ``extraction``, read from ``document``, over
    the system ``snapshot`` holds, the ends of its relations resolved as
    ``ends`` says too."""
    out = DocumentWrite(document)
    names = Names(snapshot.terms)
    own: dict[str, str] = {}

    def own_term(
        name: str, definition: str | None, citation: Citation, **more: Any
    ) -> str:
        term = i.term_id(name)
        own.setdefault(name_key(name), term)
        out.node(
            Node(
                TERM,
                term,
                {"name": name, "description": definition or None, **more},
                citation,
            )
        )
        return term

    def end(name: str) -> tuple[str, str | None] | None:
        """The id of the Term ``name`` names and, for one another document
        of the run or the graph states, its name there, under which this
        document cites it too; ``None`` when ``name`` names no Term."""
        found = resolve(name, names, own)
        if found is None and ends is not None:
            found = ends.matched.get(name_key(name))
            named = ends.named.get(name_key(name))
            if found is None and named is not None:
                return i.term_id(named), named
        return (found, None) if found is not None else None

    for term in extraction.terms:
        if term.match is not None:
            for synonym in (term.name, *(s.text for s in term.synonyms)):
                own.setdefault(name_key(synonym), term.match)
            out.additions.append(
                Addition(
                    TERM,
                    term.match,
                    i.addition_id(term.match, document.id, term.name),
                    term.definition or None,
                    term.citation,
                    _named(term, names),
                    term.codes,
                    term.matched_by,
                )
            )
        else:
            more = {**_synonyms(term.synonyms)}
            if term.codes:
                more["codes"] = list(term.codes)
            own_term(term.name, term.definition, term.citation, **more)
    for acronym in extraction.acronyms:
        out.node(
            Node(
                ACRONYM,
                i.acronym_id(acronym.name),
                {"name": acronym.name, "description": acronym.expansion},
                acronym.citation,
            )
        )
    for relation in extraction.relations:
        found = [end(name) for name in (relation.source, relation.target)]
        if found[0] is None or found[1] is None:
            continue
        for _, stated in found:
            if stated is not None:
                own_term(stated, None, relation.citation)
        source, target = found[0][0], found[1][0]
        out.link(
            Link(
                relation.kind,
                i.relation_id(relation.kind, source, target, document.id),
                (TERM, source),
                (TERM, target),
                relation.citation,
                {"name": relation.name, "cardinality": relation.cardinality},
            )
        )
    for process in extraction.processes:
        _process(out, process, snapshot)
    for rule in extraction.rules:
        _rule(out, rule, snapshot, names, own)
    for description in extraction.descriptions:
        node = description.column_id or description.table_id
        out.additions.append(
            Addition(
                COLUMN if description.column_id else TABLE,
                node,
                i.addition_id(node, document.id),
                description.text,
                description.citation,
            )
        )
    return out


def _process(out: DocumentWrite, process: i.ProcessItem, snapshot: Snapshot) -> None:
    document = out.document.id
    pid = i.process_id(document, process.name)
    out.node(
        Node(
            PROCESS,
            pid,
            {"name": process.name, "document_id": document},
            process.citation,
        )
    )
    sources = {name_key(source.name): source for source in snapshot.sources}
    previous: str | None = None
    for step in process.steps:
        sid = i.step_id(pid, step.position)
        out.node(
            Node(
                STEP,
                sid,
                {
                    "process_id": pid,
                    "position": step.position,
                    "text": step.text,
                    "document_id": document,
                },
                step.citation,
            )
        )
        out.link(
            Link(
                HAS_STEP,
                i.relation_id(HAS_STEP, pid, sid, document),
                (PROCESS, pid),
                (STEP, sid),
                None,
            )
        )
        if previous is not None:
            out.link(
                Link(
                    NEXT,
                    i.relation_id(NEXT, previous, sid, document),
                    (STEP, previous),
                    (STEP, sid),
                    None,
                )
            )
        previous = sid
        if step.role:
            role = out.node(
                Node(
                    ROLE,
                    i.role_id(step.role),
                    {"name": step.role},
                    step.role_citation or step.citation,
                )
            )
            out.link(
                Link(
                    PERFORMS,
                    i.relation_id(PERFORMS, role[1], sid, document),
                    role,
                    (STEP, sid),
                    step.citation,
                )
            )
        cited = step.system_citations or (step.citation,) * len(step.systems)
        for name, citation in zip(step.systems, cited, strict=False):
            system = out.node(Node(SYSTEM, i.system_id(name), {"name": name}, citation))
            out.link(
                Link(
                    USES,
                    i.relation_id(USES, sid, system[1], document),
                    (STEP, sid),
                    system,
                    step.citation,
                )
            )
            source = sources.get(name_key(name))
            if source is not None:
                out.link(
                    Link(
                        SAME_AS,
                        i.relation_id(SAME_AS, system[1], source.schema_id, document),
                        system,
                        (SCHEMA, source.schema_id),
                        citation,
                    )
                )


def _rule(
    out: DocumentWrite,
    rule: i.RuleItem,
    snapshot: Snapshot,
    names: Names,
    own: dict[str, str],
) -> None:
    document = out.document.id
    rid = i.rule_id(document, rule.text)
    out.node(
        Node(
            BUSINESS_RULE,
            rid,
            {"text": rule.text, "document_id": document},
            rule.citation,
        )
    )
    for name in rule.about:
        target = _about(name, snapshot, names, own)
        if target is not None:
            out.link(
                Link(
                    ABOUT,
                    i.relation_id(ABOUT, rid, target[1], document),
                    (BUSINESS_RULE, rid),
                    target,
                    rule.citation,
                )
            )


def _about(
    name: str, snapshot: Snapshot, names: Names, own: dict[str, str]
) -> tuple[str, str] | None:
    """The table, column or Term ``name`` names, ``table.column`` for a
    column, or a column name only one table has."""
    table = snapshot.table_named(name)
    if table is not None:
        return TABLE, table.id
    if "." in name:
        owner, _, column_name = name.rpartition(".")
        table = snapshot.table_named(owner.rsplit(".", 1)[-1])
        column = table.column(column_name) if table is not None else None
        if column is not None:
            return COLUMN, column.id
    columns = {
        column.id
        for table in snapshot.tables
        if (column := table.column(name)) is not None
    }
    if len(columns) == 1:
        return COLUMN, columns.pop()
    term = resolve(name, names, own)
    return (TERM, term) if term is not None else None
