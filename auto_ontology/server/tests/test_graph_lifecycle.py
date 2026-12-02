# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The app's first start on the graph store, and its refusal of a system
built with the earlier layout (switch design 5)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from auto_ontology.server import graph_lifecycle
from auto_ontology.store import graph_schema, history, legacy
from auto_ontology.store.errors import LegacyStoreError
from auto_ontology.store.files import LocalFileStore
from auto_ontology.store.lineage import Lineage
from auto_ontology.store.testing import earlier_rondb_ontology

STORE = "graph-lifecycle-test"


def _forget() -> None:
    from auto_ontology.dal import schema as s
    from auto_ontology.dal.session import store

    checkpoint, lease = s.ontology_checkpoint, s.job_lease
    store().query_write(checkpoint.delete().where(checkpoint.c.store == STORE))
    store().query_write(lease.delete().where(lease.c.name == STORE))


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
