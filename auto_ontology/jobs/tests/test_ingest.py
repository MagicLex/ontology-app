# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Which sources one ingest run reads, in which order, and how a failure is
counted."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from auto_ontology.hopsworks.config import (
    DataSourceEntry,
    FeatureGroupRef,
    FeatureGroupsEntry,
)
from auto_ontology.hopsworks.sources_stage import SourceOutcome
from auto_ontology.jobs import ingest
from auto_ontology.jobs.runtime import UNPUBLISHED, Run

SALES = SourceOutcome("sales_mysql", {"data_source": "sales_mysql"})
CRM = SourceOutcome("crm_pg", {"data_source": "crm_pg"})
ENTRIES = (
    DataSourceEntry("sales_mysql", None, "ontmount"),
    DataSourceEntry("crm_pg", None, "crm"),
    FeatureGroupsEntry((FeatureGroupRef("web_events", 2),)),
)


@pytest.fixture
def ingested(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    from auto_ontology.ingestion_service import ingest as ingest_service

    seen: list[str] = []

    def run(database_name: str, outcome: SourceOutcome) -> None:
        seen.append(f"{database_name}.{outcome.schema}")
        if outcome.schema == "crm_pg":
            raise RuntimeError("the feature store is unreachable")

    monkeypatch.setattr(ingest_service, "run_feature_group_ingest", run)
    return seen


def test_a_failed_source_does_not_stop_the_rest(ingested: list[str]) -> None:
    assert ingest.ingest_sources("fs", [CRM, SALES]) == (1, 1)
    assert ingested == ["fs.crm_pg", "fs.sales_mysql"]


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch, ingested: list[str]) -> list[Any]:
    """The job's steps in order, the lease included."""
    from auto_ontology.catalog import feature_groups
    from auto_ontology.dal import reset
    from auto_ontology.hopsworks import config, jobs, pii_keyword
    from auto_ontology.infra import feature_flags
    from auto_ontology.ingestion_service import config as ingestion_config
    from auto_ontology.ingestion_service import rules

    found: list[Any] = []

    @contextlib.contextmanager
    def pipeline(kind: str, wait_seconds: float = 0) -> Iterator[Run]:
        found.append("lease")
        yield UNPUBLISHED
        found.append("released")

    def prepare(only: str | None) -> tuple[str, list[SourceOutcome], list[str]]:
        found.append(("sources stage", only))
        ready = [SALES] if only == "sales_mysql" else [SALES, CRM]
        return "fs", ready, [] if only else ["feature_groups"]

    monkeypatch.setattr(ingest, "pipeline", pipeline)
    monkeypatch.setattr(ingest, "prepare_sources", prepare)
    monkeypatch.setattr(config, "load", lambda: SimpleNamespace(sources=ENTRIES))
    monkeypatch.setattr(
        feature_flags, "seed_from_config", lambda c: found.append("seed")
    )
    monkeypatch.setattr(
        feature_groups,
        "remove_unselected",
        lambda db, selected: found.append(("remove", db, sorted(selected))) or [],
    )
    monkeypatch.setattr(reset, "delete_all_vectors", lambda name: None)
    monkeypatch.setattr(rules, "replay_rules", lambda stage: found.append("rules"))
    monkeypatch.setattr(
        pii_keyword,
        "keep_pii_keywords",
        lambda db, outcomes: found.append(("pii", [o.schema for o in outcomes])),
    )
    monkeypatch.setattr(
        ingestion_config, "is_semantic_compilation_enabled", lambda: True
    )
    monkeypatch.setattr(jobs, "start_pipeline_job", lambda step: found.append(step))
    return found


def test_the_sources_stage_runs_before_the_lease_and_compile_after_it(
    steps: list[Any], ingested: list[str]
) -> None:
    assert ingest.main([]) == 1
    assert steps == [
        ("sources stage", None),
        "lease",
        "seed",
        ("remove", "fs", ["crm_pg", "feature_groups", "sales_mysql"]),
        "rules",
        ("pii", ["sales_mysql", "crm_pg"]),
        "released",
        "compile",
    ]
    assert ingested == ["fs.sales_mysql", "fs.crm_pg"]


def test_one_source_alone_removes_no_other(
    steps: list[Any], ingested: list[str]
) -> None:
    assert ingest.main(["--source", "sales_mysql"]) == 0
    assert ("sources stage", "sales_mysql") in steps
    assert not [step for step in steps if step[0] == "remove"]
    assert ingested == ["fs.sales_mysql"]


def test_a_source_ontology_yaml_names_but_the_stage_could_not_ready_fails_the_run(
    steps: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ingest, "prepare_sources", lambda only: ("fs", [], ["sales_mysql"])
    )
    assert ingest.main([]) == 1
    # Nothing was ingested: no rules, no compile.
    assert "rules" not in steps and "compile" not in steps


def test_the_feature_groups_a_tables_all_stands_for_are_not_removed(
    steps: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """ontology.yaml names no feature_groups entry; the sources stage adds
    the one a tables: all over the project's online database stands for."""
    from auto_ontology.hopsworks import config

    implied = SourceOutcome("feature_groups", {"feature_groups": "all"})
    monkeypatch.setattr(config, "load", lambda: SimpleNamespace(sources=(ENTRIES[0],)))
    monkeypatch.setattr(
        ingest, "prepare_sources", lambda only: ("fs", [SALES, implied], [])
    )

    assert ingest.main([]) == 0

    assert ("remove", "fs", ["feature_groups", "sales_mysql"]) in steps
