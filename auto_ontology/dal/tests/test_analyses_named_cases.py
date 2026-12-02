# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What SQL gave the analyses group without being asked, held on relate.

Each test names one guarantee: a column default, a NOT NULL column, a CHECK
vocabulary, a unique key and its collation, a one-to-one link, a cascade, a
transaction, a provenance stamp, an index. They run in a job's binding on a
new store of their own.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import relate

from auto_ontology.dal import custom_analyses
from auto_ontology.dal import settings as acronyms
from auto_ontology.dal.tests import support
from auto_ontology.store import cypher, graph_schema, provenance
from auto_ontology.store.context import graph, graph_transaction
from auto_ontology.store.provenance import Source
from auto_ontology.store.writer import Writer

MISSING = "00000000-0000-4000-8000-00000000dead"
QUERY = {"database": "shop", "metrics": ["revenue"], "limit": None}


@pytest.fixture
def job(tmp_path: Path) -> Iterator[Writer]:
    from auto_ontology.infra.mysql import store_configured

    if not store_configured():
        pytest.skip("MYSQL_* not set: the history and the lease are in RonDB")
    with support.graph_job(tmp_path) as writer:
        yield writer


def _node(label: str, **values: object) -> str:
    return cypher.merge_node(graph_schema.node(label), values)


def _props(label: str, node_id: str) -> dict[str, Any]:
    return graph().read(
        f"MATCH (n:{label} {{id: $id}}) RETURN properties(n) AS p", {"id": node_id}
    )[0]["p"]


# ---------------------------------------------------------------------------
# Defaults, NOT NULL columns and CHECK vocabularies
# ---------------------------------------------------------------------------


def test_new_nodes_get_the_defaults_their_columns_had(job: Writer) -> None:
    analysis = _props(
        "CustomAnalysis", custom_analyses.insert_suggestion("Q", None, QUERY)["id"]
    )
    assert (analysis["origin"], analysis["state"]) == ("suggested", "suggested")
    assert "description" not in analysis
    acronym = acronyms.create_acronym("ARR")
    assert acronym["description"] == ""
    assert acronym["created_at"] == acronym["updated_at"]


def test_a_not_null_column_is_required_of_every_writer(job: Writer) -> None:
    for statement in (
        "CREATE (n:CustomAnalysis {id: 'c', name: 'c', origin: 'suggested'})",
        "CREATE (n:Acronym {id: 'e', name: 'e', created_at: 1, updated_at: 1})",
    ):
        with pytest.raises(relate.IntegrityError):
            cypher.write(f"{statement} SET n += $prov")


def test_a_value_outside_a_check_vocabulary_is_refused_before_the_write(
    job: Writer,
) -> None:
    found = custom_analyses.insert_suggestion("Q", None, QUERY)
    model = graph_schema.node(graph_schema.CUSTOM_ANALYSIS)
    for values in ({"origin": "robot"}, {"state": "maybe"}):
        with pytest.raises(ValueError):
            model.created({"name": "x", **values})
    with pytest.raises(ValueError, match="no analysis state"):
        custom_analyses.set_suggestion_state(found["id"], "maybe")
    assert _props("CustomAnalysis", found["id"])["state"] == "suggested"


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def test_names_are_exact_and_case_sensitive_as_utf8mb4_bin_made_them(
    job: Writer,
) -> None:
    custom_analyses.insert_suggestion("Q", None, QUERY)
    assert custom_analyses.find_analysis_by_name("q", None) is None
    assert custom_analyses.insert_suggestion("q", None, QUERY)["name"] == "q"
    acronyms.create_acronym("ARR")
    acronyms.create_acronym("arr")
    with pytest.raises(relate.IntegrityError), graph_transaction():
        acronyms.create_acronym("ARR")


def test_trailing_spaces_are_compared_exactly(job: Writer) -> None:
    """A name with a trailing space is another one. utf8mb4_bin is a PAD
    SPACE collation, so RonDB's comparisons and unique keys ignored trailing
    spaces; the graph compares exactly."""
    marker = uuid.uuid4().hex[:8]
    name = f"PAD{marker}"
    custom_analyses.insert_suggestion(name, None, QUERY)
    assert custom_analyses.find_analysis_by_name(f"{name}  ", None) is None
    acronyms.create_acronym(name)
    assert acronyms.find_acronym(f"{name} ") is None
    assert acronyms.create_acronym(f"{name} ")["name"] == f"{name} "


# ---------------------------------------------------------------------------
# Visibility
# ---------------------------------------------------------------------------


def test_a_suggestion_shows_until_rejected(job: Writer) -> None:
    found = custom_analyses.insert_suggestion("Q", None, QUERY)
    assert found["structured_query"] == QUERY and found["origin"] == "suggested"
    assert [r["id"] for r in custom_analyses.list_custom_analyses()] == [found["id"]]
    custom_analyses.set_suggestion_state(found["id"], "rejected")
    assert custom_analyses.list_custom_analyses() == []
    assert custom_analyses.list_suggestions("shop")[0]["state"] == "rejected"
    with pytest.raises(custom_analyses.CustomAnalysisNameConflict):
        custom_analyses.insert_suggestion("Q", None, QUERY)


# ---------------------------------------------------------------------------
# Deletes
# ---------------------------------------------------------------------------


def test_an_acronym_owns_nothing(job: Writer) -> None:
    created = acronyms.create_acronym("ARR")
    assert acronyms.delete_acronym(created["id"]) is True
    assert acronyms.delete_acronym(created["id"]) is False
    assert support.graph_counts() == (0, 0)


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def test_an_acronym_update_names_only_name_and_description(job: Writer) -> None:
    created = acronyms.create_acronym("ARR", "Annual")
    assert acronyms.update_acronym(MISSING, colour="red") is None
    with pytest.raises(ValueError, match="colour"):
        acronyms.update_acronym(created["id"], colour="red")
    updated = acronyms.update_acronym(created["id"], description="Annual recurring")
    assert updated is not None and updated["updated_at"] > created["updated_at"]
    assert updated["created_at"] == created["created_at"]


def test_acronyms_made_at_one_instant_list_by_id(job: Writer) -> None:
    from auto_ontology.dal import types as dal_types

    instant = datetime(2100, 1, 1, tzinfo=UTC)
    with mock.patch.object(dal_types, "datetime", mock.Mock(now=lambda tz: instant)):
        made = [acronyms.create_acronym(name)["id"] for name in ("A", "B", "C")]
    assert [r["id"] for r in acronyms.list_acronyms()] == sorted(made)
    assert [r["id"] for r in acronyms.list_acronyms(newest_first=True)] == sorted(
        made, reverse=True
    )


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------


def test_a_suggestion_is_stamped_as_the_caller(job: Writer) -> None:
    with provenance.source(Source.MODEL, "m-1"):
        found = custom_analyses.insert_suggestion("Q", None, QUERY)
    stamped = _props("CustomAnalysis", found["id"])
    assert (stamped["src"], stamped["src_ref"]) == ("model", "m-1")


def test_a_certify_restamps_a_suggestion_and_keeps_its_gen(job: Writer) -> None:
    with provenance.source(Source.MODEL, "m-1"):
        found = custom_analyses.insert_suggestion("Q", None, {"database": "d"})
    before = _props("CustomAnalysis", found["id"])
    job.operation_id = "certify"
    with provenance.source(Source.PERSON):
        custom_analyses.set_suggestion_state(found["id"], "certified")
        custom_analyses.set_suggestion_state(found["id"], "certified")
    after = _props("CustomAnalysis", found["id"])
    assert (before["src"], before["src_ref"]) == ("model", "m-1")
    assert after["src"] == "person" and "src_ref" not in after
    assert after["gen"] == before["gen"] and after["at"] > before["at"]


def test_a_write_that_changes_nothing_keeps_the_stamp(job: Writer) -> None:
    found = custom_analyses.insert_suggestion("Q", None, QUERY)
    before = _props("CustomAnalysis", found["id"])
    job.operation_id = "again"
    with provenance.source(Source.PERSON):
        custom_analyses.set_suggestion_state(found["id"], "suggested")
    assert _props("CustomAnalysis", found["id"]) == before


# ---------------------------------------------------------------------------
# A read that names what it wants seeks an index
# ---------------------------------------------------------------------------


def test_a_read_or_write_by_id_name_or_key_scans_no_label(job: Writer) -> None:
    suggestion = custom_analyses.insert_suggestion("Q", None, QUERY)
    acronym = acronyms.create_acronym("ARR")
    point: dict[str, Any] = {
        "find_analysis_by_name": lambda: custom_analyses.find_analysis_by_name(
            "Q", None
        ),
        "list_suggestions": lambda: custom_analyses.list_suggestions("shop"),
        "get_suggestion": lambda: custom_analyses.get_suggestion(suggestion["id"]),
        "set_suggestion_state": lambda: custom_analyses.set_suggestion_state(
            suggestion["id"], "certified"
        ),
        "find_acronym": lambda: acronyms.find_acronym("ARR"),
        "update_acronym": lambda: acronyms.update_acronym(acronym["id"], name="ARR"),
        "delete_acronym": lambda: acronyms.delete_acronym(acronym["id"]),
    }
    found = {name: support.scans(job, read) for name, read in point.items()}
    assert {name: scans for name, scans in found.items() if scans} == {}


# ---------------------------------------------------------------------------
# Failing open
# ---------------------------------------------------------------------------


def test_a_read_that_fails_open_still_raises_without_a_graph() -> None:
    """A store failure degrades retrieval, as on RonDB; a thread started
    without ``carry()`` is a programming error and must not look like an
    empty ontology."""
    from auto_ontology.store.context import GraphNotBoundError

    with pytest.raises(GraphNotBoundError):
        custom_analyses.custom_analysis_exists("shop")


def test_a_store_failure_degrades_a_retrieval_read(job: Writer) -> None:
    failing = mock.Mock(side_effect=relate.Error("the store went away"))
    with (
        mock.patch.object(cypher, "read", failing),
        mock.patch.object(cypher, "read_rows", failing),
    ):
        assert custom_analyses.custom_analysis_exists("shop") is True
