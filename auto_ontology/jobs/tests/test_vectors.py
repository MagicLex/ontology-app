# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The jobs' vectors (plan D15, D17): a candidate of the vectors lineage
beside the graph's, published right after it at each publication point, and
built again from an accepted graph alone (P1b exit 1, on the wired system).
"""

from __future__ import annotations

import dataclasses
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import relate

from auto_ontology.jobs import embed, runtime
from auto_ontology.jobs.runtime import JobStore, VectorsLineage
from auto_ontology.jobs.tests.conftest import _forget
from auto_ontology.store import changes, context, history
from auto_ontology.store.files import CHECKPOINT_PREFIX, LocalFileStore
from auto_ontology.store.lineage import Lineage
from auto_ontology.vectors import bound as bound_vectors
from auto_ontology.vectors import render, schema
from auto_ontology.vectors.store import VectorsStore
from auto_ontology.vectors.tests import support
from auto_ontology.vectors.tests.support import SPACE, FakeEmbedder

VECTORS_STORE = "vectors-jobs"


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def with_vectors(
    local_store: JobStore,
    tmp_path: Path,
    embedder: FakeEmbedder,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[JobStore]:
    """The jobs' store with a vectors lineage of its own, at generation 0."""
    _forget(VECTORS_STORE)
    history.ensure_generation_zero(VECTORS_STORE)
    lineage = Lineage(
        system="jobs-test",
        store=VECTORS_STORE,
        files=LocalFileStore(tmp_path / "vectors-store"),
        model=schema.VECTORS_MODEL,
    )
    store = dataclasses.replace(
        local_store, vectors=VectorsLineage(lineage, SPACE, embedder)
    )
    monkeypatch.setattr(runtime, "job_store", lambda: store)
    yield store
    _forget(VECTORS_STORE)


def _vectors_of(store: JobStore) -> dict[str, Any]:
    """What the vectors head holds: each vector's label, text, metadata,
    fingerprint and values, and the graph checkpoint it names."""
    assert store.vectors is not None
    head = history.head(store.vectors.lineage.store)
    root = store.vectors.lineage.files.root  # type: ignore[attr-defined]
    db = relate.connect(str(root / f"{CHECKPOINT_PREFIX}{head.id}"), read_only=True)
    try:
        held = VectorsStore(
            lambda query, parameters: [
                dict(row) for row in db.execute(query, parameters)
            ]
        )
        ids = list(held.fingerprints())
        stored, values = held.stored(ids), held.vectors(ids)
        return {
            "graph": None
            if held.state().graph is None
            else held.state().graph.checkpoint,
            "vectors": {
                node_id: (
                    stored[node_id].label,
                    stored[node_id].text,
                    stored[node_id].metadata,
                    stored[node_id].fingerprint,
                    values[node_id].tolist(),
                )
                for node_id in ids
            },
        }
    finally:
        db.close()


def _graph_head(store: JobStore) -> history.Head:
    return history.head(store.lineage.store)


def _seed_and_refresh(run: runtime.Run) -> dict[str, str]:
    """The shop, written and refreshed as a job writes, and published."""
    shop = support.seed_shop()
    bound_vectors.refresh(
        {
            kind: [row["metadata"]["id"] for row in render.rows(kind)]
            for kind in render.KINDS
        }
    )
    run.publish("the shop")
    return shop


def test_a_job_publishes_the_vectors_built_for_the_graph_right_after_it(
    with_vectors: JobStore,
) -> None:
    with runtime.pipeline("ingest") as run:
        shop = _seed_and_refresh(run)

    published = _vectors_of(with_vectors)
    assert published["graph"] == _graph_head(with_vectors).id
    assert set(published["vectors"]) >= {
        shop["Order"],
        shop["orders"],
        shop["order_count"],
    }
    assert len(published["vectors"]) == 16
    assert history.head(VECTORS_STORE).generation == 2


def test_the_vectors_rebuilt_from_the_accepted_graph_alone_are_those_the_jobs_wrote(
    with_vectors: JobStore,
) -> None:
    """P1b exit 1 on the wired system: the vectors a job's writes refreshed
    and published, against the embed job's rebuild of a deleted vectors store
    from the accepted graph and nothing else."""
    with runtime.pipeline("ingest") as run:
        _seed_and_refresh(run)
    written = _vectors_of(with_vectors)

    assert with_vectors.vectors is not None
    _forget(VECTORS_STORE)
    shutil.rmtree(with_vectors.vectors.lineage.files.root)  # type: ignore[attr-defined]
    history.ensure_generation_zero(VECTORS_STORE)

    assert embed.main([]) == 0

    rebuilt = _vectors_of(with_vectors)
    assert rebuilt == written
    assert {label for label, *_ in rebuilt["vectors"].values()} == set(render.KINDS)


def test_a_discard_drops_the_vectors_written_since_the_last_publication(
    with_vectors: JobStore,
) -> None:
    with runtime.pipeline("ingest") as run:
        shop = _seed_and_refresh(run)
        support.node("Term", name="Gone", description="Never published.")
        bound_vectors.reconcile()
        vectors = context.vectors()
        assert len(vectors.store.fingerprints()) == 17

        run.discard("a failed source")

        assert len(context.vectors().store.fingerprints()) == 16
        run.publish("what is left")

    assert shop["Order"] in _vectors_of(with_vectors)["vectors"]
    assert len(_vectors_of(with_vectors)["vectors"]) == 16


def test_a_writer_reconciles_vectors_built_for_another_generation(
    with_vectors: JobStore, embedder: FakeEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pod that died between the two publications left vectors one step
    behind the graph: the next writer brings them up to date at check-out."""
    from auto_ontology.jobs.runtime import JobVectors

    with runtime.pipeline("ingest") as run:
        _seed_and_refresh(run)
    monkeypatch.setattr(JobVectors, "publish", lambda self, graph: None)
    with runtime.pipeline("ingest") as run:
        support.node("Term", name="Late", description="Published alone.")
        run.publish("the graph alone")
    monkeypatch.undo()
    monkeypatch.setattr(runtime, "job_store", lambda: with_vectors)
    assert _vectors_of(with_vectors)["graph"] != _graph_head(with_vectors).id

    embedder.calls.clear()
    with runtime.pipeline("embed") as run:
        assert embedder.embedded == ["Term: Late. Published alone."]
        run.publish_vectors("the check-out")

    assert _vectors_of(with_vectors)["graph"] == _graph_head(with_vectors).id


def test_a_failed_embedding_publishes_the_rest_without_naming_the_graph(
    with_vectors: JobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    with runtime.pipeline("ingest") as run:
        _seed_and_refresh(run)
    before = _vectors_of(with_vectors)["graph"]

    def failing(texts: list[str]) -> list[list[float]]:
        raise ConnectionError("endpoint down")

    assert with_vectors.vectors is not None
    store = dataclasses.replace(
        with_vectors,
        vectors=dataclasses.replace(with_vectors.vectors, embed=failing),
    )
    monkeypatch.setattr(runtime, "job_store", lambda: store)
    with runtime.pipeline("ingest") as run:
        support.node("Term", name="Unembedded", description="Endpoint down.")
        bound_vectors.refresh({render.TERM: [_term("Unembedded")]})
        run.publish("a term the model could not embed")

    published = _vectors_of(with_vectors)
    assert published["graph"] == before != _graph_head(with_vectors).id
    assert len(published["vectors"]) == 16


def _term(name: str) -> str:
    [row] = context.graph().read(
        "MATCH (t:Term) WHERE t.name = $name RETURN t.id AS id", {"name": name}
    )
    return row["id"]


def test_garbage_collection_keeps_the_last_two_vectors_generations(
    with_vectors: JobStore,
) -> None:
    for name in ("one", "two", "three"):
        with runtime.pipeline("ingest") as run:
            support.node("Term", name=name, description=name)
            bound_vectors.refresh({render.TERM: [_term(name)]})
            run.publish(name)

    assert with_vectors.vectors is not None
    rows = history.rows(VECTORS_STORE)
    accepted = [row for row in rows if row["state"] == history.ACCEPTED]
    root = with_vectors.vectors.lineage.files.root  # type: ignore[attr-defined]
    held = sorted(path.name for path in root.iterdir())
    assert len([row for row in accepted if row["generation"] > 0]) == 2
    assert held == sorted(
        f"{CHECKPOINT_PREFIX}{row['id']}" for row in accepted if row["generation"] > 0
    )


def test_a_point_publishes_the_vectors_alone_when_only_they_changed(
    with_vectors: JobStore, embedder: FakeEmbedder
) -> None:
    """Finding F4: a step that changed nothing publishes nothing, and one
    that changed only the vectors, a stale vector made current, publishes
    them alone."""
    with runtime.pipeline("ingest") as run:
        _seed_and_refresh(run)
    graph, vectors = _graph_head(with_vectors), history.head(VECTORS_STORE)

    with runtime.pipeline("compile") as run:
        start = changes.mark()
        assert runtime.publish_changes(run, "nothing", start) == changes.Changes()
        assert (_graph_head(with_vectors), history.head(VECTORS_STORE)) == (
            graph,
            vectors,
        )

        bound = bound_vectors.bound()
        assert isinstance(bound, runtime.JobVectors)
        customer = _term("Customer")
        bound.store.remove([customer])
        start = changes.mark()
        bound_vectors.reconcile()
        found = runtime.publish_changes(run, "a stale vector", start)

    assert found == changes.Changes(vectors=True)
    assert _graph_head(with_vectors) == graph
    assert history.head(VECTORS_STORE).generation == vectors.generation + 1
    assert customer in _vectors_of(with_vectors)["vectors"]


def test_the_embedding_model_a_job_loaded_is_released_before_its_project_copy(
    with_vectors: JobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auto_ontology.hopsworks import embedding_cpu
    from auto_ontology.hopsworks.embedding_cpu import LocalModel

    class _Model:
        def encode(self, sentences: list[str], **_: Any) -> list[list[float]]:
            return [[1.0] for _ in sentences]

        def get_embedding_dimension(self) -> int:
            return 1

    model = LocalModel(
        _Model,
        name="tiny version 1",
        prefixes={"query": "", "passage": ""},
        dimension=1,
    )
    embedding_cpu.install(model)
    copied = runtime._copy_for_project
    held_at_copy: list[bool] = []

    def copy_for_project(store: JobStore) -> None:
        held_at_copy.append(model._model is not None)
        copied(store)

    monkeypatch.setattr(runtime, "_copy_for_project", copy_for_project)
    try:
        model.wait()
        with runtime.pipeline("ingest") as run:
            _seed_and_refresh(run)
            assert model._model is not None
    finally:
        embedding_cpu.install(None)

    assert held_at_copy == [False]


def test_a_job_publishes_again_the_graph_and_vectors_relate_1_4_0_wrote(
    with_vectors: JobStore, embedder: FakeEmbedder, tmp_path: Path
) -> None:
    """The first job on the installed relate, before the app: both heads are
    published again, readable, with nothing embedded again, and the project's
    copy is built from the new graph generation."""
    from auto_ontology.graph import reader
    from auto_ontology.store import graph_schema, manifest
    from auto_ontology.store.tests import support as store_support
    from auto_ontology.store.writer import first_start

    assert with_vectors.vectors is not None
    vectors = with_vectors.vectors.lineage
    # Generation 1 of each, as the first start on relate 1.4.0 published it.
    for lineage, initialise in (
        (with_vectors.lineage, graph_schema.initialise),
        (vectors, schema.initialise),
    ):
        first_start(
            lineage,
            tmp_path / "first" / lineage.store,
            initialise,
            lease_name=with_vectors.lease_name,
        )
    old_graph = store_support.publish_as_written(
        with_vectors.lineage,
        store_support.RELATE_1_4 / "graph",
        tmp_path / "old",
        lease_name=with_vectors.lease_name,
    )
    old_vectors = store_support.publish_as_written(
        vectors,
        store_support.RELATE_1_4 / "vectors",
        tmp_path / "old",
        lease_name=with_vectors.lease_name,
    )

    with runtime.pipeline("ingest"):
        pass

    graph = _graph_head(with_vectors)
    assert graph.generation == old_graph.generation + 1
    assert history.row(graph.id)["parent_id"] == old_graph.id
    assert history.head(VECTORS_STORE).generation == old_vectors.generation + 1
    for head, root in (
        (graph, with_vectors.lineage.files.root),  # type: ignore[attr-defined]
        (history.head(VECTORS_STORE), vectors.files.root),  # type: ignore[attr-defined]
    ):
        directory = root / f"{CHECKPOINT_PREFIX}{head.id}"
        assert manifest.verify(directory).relate_version == relate.__version__
    published = _vectors_of(with_vectors)
    assert published["graph"] == graph.id
    assert len(published["vectors"]) == 24
    assert embedder.calls == []
    copy = reader.project_copy(
        with_vectors.project_copies, store=with_vectors.lineage.store
    )
    assert copy.head == graph
    assert store_support.opens_read_only(copy.path)

    with runtime.pipeline("ingest"):
        pass
    assert _graph_head(with_vectors) == graph
