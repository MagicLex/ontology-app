# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The app's first start on the graph store, its refusal of a system built
with the earlier layout (switch design 5), and its start on a system relate
1.4.0 wrote."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import relate

from auto_ontology.server import graph_lifecycle
from auto_ontology.store import graph_schema, history, legacy
from auto_ontology.store.errors import LegacyStoreError
from auto_ontology.store.files import CHECKPOINT_PREFIX, LocalFileStore
from auto_ontology.store.lineage import Lineage
from auto_ontology.store.testing import earlier_rondb_ontology

STORE = "graph-lifecycle-test"


def _forget(store_name: str = STORE) -> None:
    from auto_ontology.dal import schema as s
    from auto_ontology.dal.session import store

    checkpoint, lease = s.ontology_checkpoint, s.job_lease
    store().query_write(checkpoint.delete().where(checkpoint.c.store == store_name))
    store().query_write(lease.delete().where(lease.c.name == store_name))


@pytest.fixture
def lineage(tmp_path: Path) -> Iterator[Lineage]:
    from auto_ontology.infra.mysql import store_configured

    if not store_configured():
        pytest.skip("MYSQL_* not set: the history is in RonDB")
    _forget()
    history.ensure_generation_zero(STORE)
    yield Lineage(
        system="test-lifecycle",
        store=STORE,
        files=LocalFileStore(tmp_path / "store"),
        model=graph_schema.GRAPH_MODEL,
    )
    _forget()


def _open(lineage: Lineage, tmp_path: Path) -> None:
    service = graph_lifecycle.open_service(
        lineage,
        tmp_path / "app",
        holder="app",
        lease_name=STORE,
        legacy_store=tmp_path / "relate.db",
        wait_seconds=0.0,
    )
    service.stop()


def test_a_new_system_starts_at_generation_one(
    lineage: Lineage, tmp_path: Path
) -> None:
    _open(lineage, tmp_path)
    assert history.head(STORE).generation == 1
    # A restart serves what is there.
    _open(lineage, tmp_path)
    assert history.head(STORE).generation == 1


def test_the_earlier_layouts_graph_directory_refuses_the_start(
    lineage: Lineage, tmp_path: Path
) -> None:
    (tmp_path / "relate.db").mkdir()
    with pytest.raises(LegacyStoreError, match="build it again"):
        _open(lineage, tmp_path)
    assert history.head(STORE).generation == 0


def test_an_ontology_in_rondb_refuses_the_start(
    lineage: Lineage, tmp_path: Path
) -> None:
    with earlier_rondb_ontology():
        with pytest.raises(
            LegacyStoreError, match="catalog_database and the tables after it. Delete"
        ):
            _open(lineage, tmp_path)
    assert history.head(STORE).generation == 0


def test_rondb_holds_the_earlier_ontology_when_its_tables_hold_a_database(
    lineage: Lineage,
) -> None:
    assert legacy.legacy_rondb_ontology() is None
    # A system built on the graph store before the move recorded the step and
    # left the tables empty.
    with earlier_rondb_ontology(holding_a_database=False):
        assert legacy.legacy_rondb_ontology() is None
    with earlier_rondb_ontology():
        assert "catalog_database" in (legacy.legacy_rondb_ontology() or "")
    assert legacy.legacy_rondb_ontology() is None


VECTORS = "vectors-lifecycle-test"


def test_a_system_relate_1_4_0_wrote_is_published_again_and_served(
    lineage: Lineage, tmp_path: Path
) -> None:
    """The graph's head and the vectors relate-db 1.4.0 wrote, served by the
    app on the installed relate: the graph published again before it is
    served, the vectors at their next publication, with nothing embedded
    again, and the project's copy built from the new generation."""
    from auto_ontology.graph import reader
    from auto_ontology.store import context, manifest, project_copy
    from auto_ontology.store.allowlist import ALLOWLIST
    from auto_ontology.store.tests import support
    from auto_ontology.vectors import schema
    from auto_ontology.vectors.serving import VectorsService
    from auto_ontology.vectors.tests.support import SPACE, FakeEmbedder

    def checkpoint(root: Path, head: history.Head) -> manifest.Manifest:
        directory = root / f"{CHECKPOINT_PREFIX}{head.id}"
        assert support.opens_read_only(directory)
        return manifest.verify(directory, head.manifest_digest)

    _forget(VECTORS)
    history.ensure_generation_zero(VECTORS)
    vectors = Lineage(
        system=lineage.system,
        store=VECTORS,
        files=LocalFileStore(tmp_path / "vectors-store"),
        model=schema.VECTORS_MODEL,
    )
    old_graph = support.publish_as_written(
        lineage, support.RELATE_1_4 / "graph", tmp_path / "old", lease_name=STORE
    )
    old_vectors = support.publish_as_written(
        vectors, support.RELATE_1_4 / "vectors", tmp_path / "old", lease_name=STORE
    )
    embedder = FakeEmbedder()

    service = graph_lifecycle.open_service(
        lineage,
        tmp_path / "app",
        holder="app",
        lease_name=STORE,
        legacy_store=tmp_path / "relate.db",
        wait_seconds=1.0,
    )
    kept = VectorsService(
        vectors,
        tmp_path / "app",
        service,
        space=SPACE,
        embed=embedder,
        holder="app",
        lease_name=STORE,
        debounce_seconds=0.3,
        follow_seconds=0.05,
        poll_seconds=0.05,
    )
    copies = project_copy.Follower(
        service,
        tmp_path / "copies",
        ALLOWLIST,
        system=lineage.system,
        model=lineage.model,
        accepted=project_copy.accepted_in(STORE),
        scratch=tmp_path / "copy-scratch",
    )
    try:
        kept.start()
        copies.start()
        graph = service.head
        assert graph.generation == old_graph.generation + 1
        assert history.row(graph.id)["parent_id"] == old_graph.id
        root = tmp_path / "store"
        assert checkpoint(root, graph).relate_version == relate.__version__
        with context.reading(service, vectors=kept):
            found = context.graph().read("MATCH (t:Term) RETURN t.name AS name")
        assert sorted(row["name"] for row in found) == [
            "Customer",
            "Product",
            "Sales Order",
            "Sales Order Line",
        ]

        support.wait_for(
            lambda: history.head(VECTORS).generation > old_vectors.generation
        )
        published = checkpoint(tmp_path / "vectors-store", history.head(VECTORS))
        assert published.relate_version == relate.__version__
        assert (
            published.counts == manifest.read(support.RELATE_1_4 / "vectors")[0].counts
        )
        assert kept.ready()
        assert embedder.calls == []

        support.wait_for(lambda: project_copy.latest(tmp_path / "copies") is not None)
        copy = reader.project_copy(tmp_path / "copies", store=STORE)
        assert copy.head == graph
        assert support.opens_read_only(copy.path)
    finally:
        copies.stop()
        kept.stop()
        service.stop()
        _forget(VECTORS)
