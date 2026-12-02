# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The launchers, when a spawned worker process re-runs them."""

from __future__ import annotations

import multiprocessing
import re

import pytest

from auto_ontology.hopsworks import launch
from auto_ontology.hopsworks.config import EmbeddingConfig, ModelConfig, OntologyConfig


def test_a_spawned_child_neither_starts_the_app_nor_runs_a_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The chat worker is spawned, and spawn re-runs the system's app.py, which
    # calls app() at import; a second server there fails on the port.
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("bootstrap ran in a spawned child")

    monkeypatch.setattr(multiprocessing, "parent_process", lambda: object())
    monkeypatch.setattr(launch, "bootstrap", refuse)
    launch.app()
    launch.job("ingest")


def test_the_systems_own_tables_are_its_app_tables_and_entity_tables() -> None:
    config = OntologyConfig(
        name="sales-ontology",
        app="sales-ontology",
        feature_store=None,
        embedding=EmbeddingConfig(mode="external", dimension=1024),
        llm=ModelConfig(mode="external"),
    )
    own = re.compile(launch.own_tables(config, "app_sales_ontology__"))

    for table in (
        "app_sales_ontology__term",
        "customer_entity_alias_1",
        "customer_entity_vectors_1",
    ):
        assert own.search(table), table
    for table in (
        "sales_orders",
        "sales_ontology_semantic_1",
        "my_app_sales_ontology__x",
        "customer_entity_alias_2",
    ):
        assert not own.search(table), table


def test_there_is_no_graph_step() -> None:
    # The jobs and the app publish the graph as they write it.
    assert "graph" not in launch.JOB_MODULES


def test_a_step_the_launcher_does_not_run_exits_before_logging_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def bootstrap(argv: list[str], *, job: bool) -> list[str]:
        raise AssertionError("logged in for a step that does not run")

    monkeypatch.setattr(launch, "_in_spawned_child", lambda: False)
    monkeypatch.setattr(launch, "bootstrap", bootstrap)

    with pytest.raises(SystemExit, match="No pipeline step 'graph': the steps are"):
        launch.job("graph")


class _Loading:
    """A model :func:`~auto_ontology.hopsworks.embedding_cpu.start` began
    loading, whose load fails with ``error``."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.waited = False

    def wait(self) -> None:
        self.waited = True
        raise self.error


@pytest.mark.parametrize("job", [True, False])
def test_a_job_waits_for_the_embedding_model_before_its_step_and_the_app_does_not(
    monkeypatch: pytest.MonkeyPatch, job: bool
) -> None:
    from auto_ontology.hopsworks import embedding_cpu
    from auto_ontology.hopsworks.models import ModelConfigError

    loading = _Loading(ModelConfigError("answers 384 dimensions"))
    started: list[tuple[EmbeddingConfig, str]] = []

    def start(config: EmbeddingConfig, files: str, *, now: bool = True) -> _Loading:
        assert now
        started.append((config, files))
        return loading

    monkeypatch.setattr(embedding_cpu, "start", start)
    config = OntologyConfig(
        name="sales-ontology",
        app="sales-ontology",
        feature_store=None,
        embedding=EmbeddingConfig(
            mode="cpu", model="e5", model_version=1, dimension=768
        ),
        llm=ModelConfig(mode="external"),
    )

    if job:
        with pytest.raises(ModelConfigError, match="384 dimensions"):
            launch.load_embedding_model(config, "/hopsfs/Models/e5/1/Files", job=True)
    else:
        launch.load_embedding_model(config, "/hopsfs/Models/e5/1/Files", job=False)

    assert started == [(config.embedding, "/hopsfs/Models/e5/1/Files")]
    assert loading.waited is job


@pytest.mark.parametrize(
    ("step", "at_start"), [("documents", False), ("compile", True), ("ingest", True)]
)
def test_the_documents_job_loads_the_embedding_model_only_when_it_embeds(
    monkeypatch: pytest.MonkeyPatch, step: str, at_start: bool
) -> None:
    from types import SimpleNamespace

    asked: list[bool] = []

    def bootstrap(argv: list[str], *, job: bool, embed_at_start: bool) -> list[str]:
        asked.append(embed_at_start)
        return []

    monkeypatch.setattr(launch, "_in_spawned_child", lambda: False)
    monkeypatch.setattr(launch, "bootstrap", bootstrap)
    monkeypatch.setattr(
        launch, "import_module", lambda name: SimpleNamespace(main=lambda rest: 0)
    )

    with pytest.raises(SystemExit) as ended:
        launch.job(step)

    assert (ended.value.code, asked) == (0, [at_start])


def test_a_model_loaded_when_needed_is_installed_and_not_loaded_until_then(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from auto_ontology.hopsworks import embedding_cpu
    from auto_ontology.hopsworks.tests.test_embedding_cpu import FakeModel

    loads: list[str] = []
    fake = FakeModel(dimension=768)
    monkeypatch.setattr(
        embedding_cpu, "_load", lambda config, files: loads.append(files) or fake
    )
    config = OntologyConfig(
        name="sales-ontology",
        app="sales-ontology",
        feature_store=None,
        embedding=EmbeddingConfig(
            mode="cpu", model="e5", model_version=1, dimension=768
        ),
        llm=ModelConfig(mode="external"),
    )
    try:
        launch.load_embedding_model(config, "files", job=True, now=False)
        assert loads == []

        assert len(embedding_cpu.encode(["a"], "passage", timeout=10)) == 1
        assert loads == ["files"]
    finally:
        embedding_cpu.install(None)
