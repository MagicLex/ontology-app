# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The wwi example documents read and split as the documents job stores
them, the labelled items of ``expected.yaml``, and a fake strong model."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from auto_ontology.documents.extract import Usage
from auto_ontology.documents.items import (
    CatalogColumn,
    CatalogTable,
    Snapshot,
    SystemTerm,
)
from auto_ontology.documents.model import ReadDocument, document_id, passage_id
from auto_ontology.documents.reader import read
from auto_ontology.documents.splitter import split
from auto_ontology.documents.store import PassageRow
from auto_ontology.pii_detection.text import redact

FIXTURES = Path(__file__).parent / "fixtures" / "wwi"
FIXTURES_SV = Path(__file__).parent / "fixtures" / "wwi_sv"
ROOT = "Resources/wwi"


def labelled(fixtures: Path = FIXTURES) -> dict[str, Any]:
    """A set's ``expected.yaml``: its language, system and documents."""
    return yaml.safe_load((fixtures / "expected.yaml").read_text())


def expected() -> dict[str, Any]:
    return labelled()["documents"]


def expected_sv() -> dict[str, Any]:
    return labelled(FIXTURES_SV)["documents"]


def stored(path: str, document: ReadDocument) -> list[PassageRow]:
    """``document``'s passages as the job stores them, identifiers
    replaced."""
    identifier = document_id(path)
    rows = []
    for passage in split(document):
        text, found = redact(passage.text)
        heading, _ = redact(passage.heading)
        rows.append(
            PassageRow(
                passage_id=passage_id(identifier, passage.location),
                document_id=identifier,
                path=path,
                name=Path(path).name,
                page=passage.page or 0,
                heading=heading,
                sheet=passage.sheet or "",
                cell_range=passage.cell_range or "",
                paragraph=passage.offset,
                text=text,
                language="",
                content_hash="",
                origin=passage.origin,
                page_hash="",
                pii=bool(found),
                embedding=None,
            )
        )
    return rows


def wwi(name: str, data: bytes | None = None) -> tuple[ReadDocument, list[PassageRow]]:
    """A wwi document of either set, or ``data`` under its name, read and
    stored."""
    if data is None:
        found = FIXTURES / name
        data = (found if found.exists() else FIXTURES_SV / name).read_bytes()
    document = read(name, data)
    return document, stored(f"{ROOT}/{name}", document)


def wwi_terms() -> tuple[SystemTerm, ...]:
    """The Terms of the labelled system, ids ``t-<name>``, with the
    synonyms compile gave them."""
    return tuple(
        SystemTerm(
            f"t-{term['name'].lower().replace(' ', '-')}",
            term["name"],
            synonyms=tuple(term.get("synonyms", ())),
        )
        for term in labelled()["system"]["terms"]
    )


def wwi_snapshot(**more: Any) -> Snapshot:
    """The sales tables the handbook's dictionary describes, each column
    with an id ``<table>.<column>``."""
    tables: dict[str, list[str]] = {}
    for column in expected()["wwi_handbook.md"]["columns"]:
        tables.setdefault(column["table"], []).append(column["column"])
    return Snapshot(
        tables=tuple(
            CatalogTable(
                table,
                table,
                tuple(CatalogColumn(f"{table}.{c}", c) for c in columns),
            )
            for table, columns in tables.items()
        ),
        **more,
    )


@dataclass
class FakeModel:
    """A strong model that answers each schema with what ``answers`` gives
    for it, from the system and user messages; ``None`` when it has none.
    A call whose user message holds ``fails_on`` fails: ``None``, counted
    in ``usage.failed``."""

    answers: dict[str, Callable[[str, str], Any]] = field(default_factory=dict)
    asked: list[tuple[str, str, str]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    fails_on: str | None = None

    def ask(self, system: str, user: str, schema: type[BaseModel]) -> Any:
        self.usage.calls += 1
        self.asked.append((schema.__name__, system, user))
        if self.fails_on is not None and self.fails_on in user:
            self.usage.failed += 1
            return None
        answer = self.answers.get(schema.__name__)
        if answer is None:
            return None
        found = answer(system, user)
        return None if found is None else schema.model_validate(found)


def _found(passages: dict[str, str], quote: str) -> str | None:
    from auto_ontology.documents.quotes import normalised

    wanted = normalised(quote)
    return next(
        (label for label, text in passages.items() if wanted in normalised(text)),
        None,
    )


def oracle(system: str, user: str) -> dict[str, Any]:
    """What a perfect model answers about a section of the wwi documents of
    either set: every labelled item whose quote the section holds, of the
    lists the prompt asks for, the generic words no Term has, the terms
    defined by a translation alone and the rows of code lists that say no
    more than their labels among the terms, and the refused relations among
    the relations, each judged as the labels say. A term the code makes,
    with no quote of its own, is no answer of the model's."""
    import re

    split = re.split(r"^\[(P\d+)\][^\n]*\n", user, flags=re.M)
    passages = {split[i]: split[i + 1] for i in range(1, len(split), 2)}
    answer: dict[str, list[Any]] = {
        "terms": [],
        "acronyms": [],
        "processes": [],
        "rules": [],
        "relations": [],
    }
    for document in [*expected().values(), *expected_sv().values()]:
        listed = [
            {"name": item["name"], "definition": item["quote"], **item, "generic": True}
            for item in document.get("not_terms", [])
            if item["reason"] == "generic word"
        ] + [
            {**item, "generic": False}
            for item in document.get("not_terms", [])
            if "definition" in item
        ]
        for term in [*document.get("terms", []), *listed]:
            if "quote" not in term:
                continue
            if (label := _found(passages, term["quote"])) is not None:
                answer["terms"].append(
                    {
                        "passage": label,
                        "quote": term["quote"],
                        "name": term["name"],
                        "definition": term["definition"],
                        "synonyms": [
                            {"text": s, "language": None}
                            for s in term.get("synonyms", [])
                        ]
                        + [
                            {"text": s, "language": "sv"}
                            for s in term.get("swedish", [])
                        ]
                        + [
                            {"text": s, "language": "en"}
                            for s in term.get("english", [])
                        ],
                        "codes": term.get("codes", []),
                        "generic": term.get("generic", False),
                        "reason": "",
                    }
                )
        for acronym in document.get("acronyms", []):
            if (label := _found(passages, acronym["quote"])) is not None:
                answer["acronyms"].append(
                    {
                        "passage": label,
                        "quote": acronym["quote"],
                        "name": acronym["name"],
                        "expansion": acronym["expansion"],
                    }
                )
        for relation in [
            *document.get("relationships", []),
            *document.get("refused_relationships", []),
        ]:
            if (label := _found(passages, relation["quote"])) is not None:
                answer["relations"].append(
                    {
                        "passage": label,
                        "quote": relation["quote"],
                        "kind": relation["type"],
                        "source": relation["from"],
                        "target": relation["to"],
                        "name": relation.get("name"),
                        "cardinality": relation.get("cardinality"),
                        "generic_ends": relation.get("generic_ends", []),
                    }
                )
        for process in document.get("processes", []):
            labels = [_found(passages, step["quote"]) for step in process["steps"]]
            if None in labels:
                continue
            answer["processes"].append(
                {
                    "passage": labels[0],
                    "quote": process["steps"][0]["quote"],
                    "name": process["name"],
                    "steps": [
                        {
                            "passage": label,
                            "quote": step["quote"],
                            "position": step["order"],
                            "text": step["text"],
                            "role": step["role"],
                            "systems": [step["system"]],
                        }
                        for label, step in zip(labels, process["steps"], strict=True)
                    ],
                }
            )
        for rule in document.get("business_rules", []):
            if (label := _found(passages, rule["quote"])) is not None:
                answer["rules"].append(
                    {
                        "passage": label,
                        "quote": rule["quote"],
                        "text": rule["text"],
                        "about": [],
                    }
                )
    if "processes:" not in system:
        del answer["processes"], answer["rules"]
    if "acronyms:" not in system:
        del answer["terms"], answer["acronyms"]
    return answer


def oracle_model(fails_on: str | None = None) -> FakeModel:
    return FakeModel(
        {name: oracle for name in ("GlossaryAnswer", "GuideAnswer", "BothAnswer")},
        fails_on=fails_on,
    )


def desk_glossary() -> bytes:
    """A glossary of the wwi order desk in two sections, each too long to
    share one with the other: Buying group defined in the first, Backorder
    in the second, both as the labelled documents quote them."""

    def notes(subject: str) -> str:
        return " ".join(
            f"Desk note {n} on {subject} is kept in the binder by the phone."
            for n in range(55)
        )

    return (
        "# Order desk glossary\n\n## Customers\n\n"
        "**Buying group**: A group of customers, such as Tailspin Toys or "
        "Wingtip Toys, that agrees one price list for all its members.\n\n"
        f"{notes('customers')}\n\n## Stock\n\n"
        "**Backorder**: An order line that waits for stock.\n\n"
        f"{notes('stock')}\n"
    ).encode()
