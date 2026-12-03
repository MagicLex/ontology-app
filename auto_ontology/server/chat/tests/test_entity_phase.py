# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The chat's first phase against an alias store in memory: the value anchors
the agent gets and the record the answer's sources get."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from auto_ontology.entities.aliases import AliasLookup
from auto_ontology.entities.tests.fakes import RecordingEmbedder, sample_aliases
from auto_ontology.server.chat.entity_phase import MAX_SPELLINGS, EntityPhase
from auto_ontology.server.models import SourceEntityResolution
from auto_ontology.store.context import GraphNotBoundError

LINKS = [
    {"term_id": "term-1", "term_name": "Customer", "column_id": "c-1"},
    {"term_id": "term-1", "term_name": "Customer", "column_id": "c-2"},
    {"term_id": "term-2", "term_name": "Contact", "column_id": "c-3"},
]


def _phase(
    links: Sequence[dict[str, Any]] = LINKS,
    store: AliasLookup | None = None,
    embed: Any = None,
) -> tuple[EntityPhase, list[int]]:
    opened: list[int] = []
    aliases = store or sample_aliases()

    def open_store() -> AliasLookup:
        opened.append(1)
        return aliases

    return EntityPhase(
        open_store=open_store,
        certified=lambda: links,
        embed=embed,
    ), opened


def test_a_name_in_the_question_becomes_every_spelling_of_its_entity() -> None:
    phase, _ = _phase()

    outcome = phase.run("How many orders did I.B.M. place?", database=None)

    assert outcome.anchors == [
        {
            "phrase": "I.B.M.",
            "kind": "entity",
            "tbl": "public.customers",
            "col": "company",
            "stored_value": "International Business Machines Corp.",
            "entity": 'Customer "IBM"',
        },
        {
            "phrase": "I.B.M.",
            "kind": "entity",
            "tbl": "public.accounts",
            "col": "name",
            "stored_value": "IBM",
            "entity": 'Customer "IBM"',
        },
    ]
    (record,) = [SourceEntityResolution.model_validate(r) for r in outcome.resolutions]
    assert (record.mention, record.term, record.entity_id, record.canonical_name) == (
        "I.B.M.",
        "Customer",
        "ibm",
        "IBM",
    )
    assert (record.method, record.score, record.omitted) == ("normalised", 1.0, 0)
    assert [(s.database, s.table, s.column, s.values) for s in record.spellings] == [
        ("billing", "customers", "company", ["International Business Machines Corp."]),
        ("crm", "accounts", "name", ["IBM"]),
    ]
    assert outcome.skipped is None


def test_only_the_spellings_of_the_database_asked_are_given() -> None:
    phase, _ = _phase()

    outcome = phase.run("Orders of IBM", database="CRM")

    assert [anchor["stored_value"] for anchor in outcome.anchors] == ["IBM"]
    (record,) = outcome.resolutions
    assert [spelling["database"] for spelling in record["spellings"]] == ["crm"]


def test_a_name_found_by_embedding_says_so() -> None:
    phase, _ = _phase(embed=RecordingEmbedder())

    outcome = phase.run("Revenue of Tailspin Toy this year", database=None)

    (record,) = outcome.resolutions
    assert (record["mention"], record["canonical_name"], record["method"]) == (
        "Tailspin Toy",
        "Tailspin Toys",
        "embedding",
    )
    assert 0.85 <= record["score"] < 1
    assert outcome.anchors[0]["stored_value"] == "Tailspin Toys"


def test_a_question_naming_nothing_gets_no_anchors_and_no_record() -> None:
    phase, _ = _phase(embed=RecordingEmbedder())

    outcome = phase.run("How many customers are there?", database=None)

    assert outcome.record() == {
        "entity_resolutions": [],
        "entity_resolution_skipped": None,
    }
    assert outcome.anchors == []


def test_a_spelling_of_a_column_tagged_pii_is_given_like_any_other() -> None:
    phase, _ = _phase()

    outcome = phase.run("Orders of Jo Smith", database=None)

    assert {anchor["stored_value"] for anchor in outcome.anchors} == {
        "Jo Smith",
        "J. Smith",
    }
    assert outcome.resolutions[0]["canonical_name"] == "Jo Smith"


def test_no_certified_column_opens_nothing() -> None:
    phase, opened = _phase(links=[])

    assert phase.run("Orders of IBM", database=None).record() == {
        "entity_resolutions": [],
        "entity_resolution_skipped": None,
    }
    assert opened == []


def test_a_failure_answers_without_anchors_and_says_why() -> None:
    def down() -> list[dict[str, Any]]:
        raise ConnectionError("RonDB unreachable")

    phase = EntityPhase(open_store=sample_aliases, certified=down)
    outcome = phase.run("Orders of IBM", database=None)
    assert outcome.anchors == []
    assert outcome.skipped == (
        "the certified entity columns could not be read: "
        "ConnectionError: RonDB unreachable"
    )

    attempts: list[int] = []

    def unopenable() -> AliasLookup:
        attempts.append(1)
        raise RuntimeError("no Hopsworks login")

    phase = EntityPhase(open_store=unopenable, certified=lambda: LINKS)
    for _ in range(2):
        outcome = phase.run("Orders of IBM", database=None)
        assert outcome.anchors == []
        assert outcome.skipped == (
            "the entity aliases could not be read: RuntimeError: no Hopsworks login"
        )
    assert len(attempts) == 2, "a store that failed to open is opened again"


def test_a_missing_graph_fails_the_question_instead_of_skipping_the_phase() -> None:
    def unbound() -> list[dict[str, Any]]:
        raise GraphNotBoundError("no graph is bound here")

    phase = EntityPhase(open_store=sample_aliases, certified=unbound)

    with pytest.raises(GraphNotBoundError):
        phase.run("Orders of IBM", database=None)


def test_an_embedder_that_fails_keeps_the_names_found_by_spelling() -> None:
    def down(_texts: Sequence[str]) -> list[list[float]]:
        raise TimeoutError("embedder timed out")

    phase, _ = _phase(embed=down)

    outcome = phase.run("Orders of IBM and Tailspin Toy", database=None)

    assert {anchor["stored_value"] for anchor in outcome.anchors} == {
        "IBM",
        "International Business Machines Corp.",
    }
    assert outcome.skipped == (
        "names were not looked up by embedding: TimeoutError: embedder timed out"
    )


def test_an_entity_with_many_spellings_gives_at_most_the_limit() -> None:
    from auto_ontology.entities.tests.fakes import CUSTOMER, alias_row

    store = sample_aliases()
    store.write(
        CUSTOMER,
        [alias_row(f"IBM {n}", "ibm", "IBM") for n in range(MAX_SPELLINGS + 5)],
    )
    phase, _ = _phase(store=store)

    outcome = phase.run("Orders of IBM", database=None)

    assert len(outcome.anchors) == MAX_SPELLINGS
    assert outcome.resolutions[0]["omitted"] == 7


def test_a_feature_store_that_fails_is_a_skipped_lookup_not_no_entity() -> None:
    from auto_ontology.hopsworks.entity_aliases import HopsworksAliasStore
    from auto_ontology.hopsworks.tests.alias_fakes import (
        ClientError,
        Feature,
        FeatureStore,
        Marks,
    )

    fs = FeatureStore()
    fs.failure = fs.listing_failure = ClientError(503)
    store = HopsworksAliasStore(
        fs,
        system="sales",
        prefix="sales",
        dimension=64,
        feature=Feature,
        embedding_index=lambda name, dimension: (name, dimension),
        marks=Marks(),
    )
    phase = EntityPhase(open_store=lambda: store, certified=lambda: LINKS)

    outcome = phase.run("Orders of IBM", database=None)

    assert outcome.anchors == []
    assert outcome.skipped is not None
    assert outcome.skipped.startswith(
        "the entity aliases could not be read: AliasesUnavailable:"
    )
