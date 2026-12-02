# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Where a job's work leaves the thread that holds its graph binding: each
thread pool of the ingest and compile code runs its work in the submitting
thread's binding and ``provenance.source`` block."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from auto_ontology.store import context, provenance
from auto_ontology.store.provenance import Source

_SOURCE = (Source.MODEL, "pool-test")


class Recorder:
    """A job's writer as :func:`context.job` uses it, recording the thread of
    every statement and running none."""

    def __init__(self) -> None:
        self.lease = SimpleNamespace(holder="test")
        self.operation_id = "operation"
        self.threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    def execute(
        self, query: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            self.threads.append(threading.current_thread())
        return []

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


class Probe:
    """Stands in for the store work a pool runs: reads the bound graph and
    records the ``provenance.source`` block it ran in."""

    def __init__(self) -> None:
        self.sources: list[object] = []
        self._lock = threading.Lock()

    def __call__(self, *args: object, **kwargs: object) -> None:
        context.graph().read("RETURN 1")
        with self._lock:
            self.sources.append(provenance.current())


def _schema_service(monkeypatch: pytest.MonkeyPatch, probe: Probe) -> None:
    from auto_ontology.catalog.services import schema as service

    monkeypatch.setattr(service, "add_schemas_edge", lambda *args: None)
    monkeypatch.setattr(service, "merge_schema_nodes", lambda *args: None)
    monkeypatch.setattr(service, "merge_schema_edges", probe)
    schema = SimpleNamespace(
        get_db_schema_edge=lambda: None,
        get_table_nodes=lambda: [],
        get_column_nodes=lambda: [],
        get_schema_to_tables_edges=lambda: [],
        get_edges_per_table=lambda: [["a"], ["b"], ["c"], ["d"]],
        get_schema_name=lambda: "main",
    )
    service.add_schema(schema, datetime.now(UTC), 3)


def _pipeline(monkeypatch: pytest.MonkeyPatch, probe: Probe) -> None:
    from auto_ontology.semantic import pipeline

    def context_of(table_id: str) -> dict[str, Any]:
        probe()
        return {"columns": []}

    monkeypatch.setattr(pipeline, "reset_sampling_breaker", lambda database: None)
    monkeypatch.setattr(
        pipeline,
        "fetch_all_tables_without_term",
        lambda database: [{"id": name, "name": name} for name in "abcd"],
    )
    monkeypatch.setattr(pipeline, "is_distinct_value_probing_enabled", lambda: False)
    monkeypatch.setattr(pipeline, "is_semantic_fk_db_query_prevented", lambda: True)
    monkeypatch.setattr(pipeline, "is_cancelled", lambda: False)
    monkeypatch.setattr(pipeline, "fetch_table_context", context_of)
    pipeline.compile_semantic_layer("sales", domain_summary=SimpleNamespace())


def _semantic_fk(monkeypatch: pytest.MonkeyPatch, probe: Probe) -> None:
    from auto_ontology.semantic import semantic_fk

    def resolve(*args: object) -> None:
        probe()

    monkeypatch.setattr(
        semantic_fk,
        "find_unlinked_fk_columns",
        lambda database: [
            {"id": name, "table_name": "orders", "name": name} for name in "abcd"
        ],
    )
    monkeypatch.setattr(semantic_fk, "_build_retriever", lambda database: object())
    monkeypatch.setattr(semantic_fk, "is_semantic_fk_db_query_prevented", lambda: True)
    monkeypatch.setattr(semantic_fk, "fetch_table_families", lambda database: [])
    monkeypatch.setattr(semantic_fk, "_resolve_via_vdb", resolve)
    semantic_fk._resolve_semantic_fks("sales")


def _attribute_descriptions(monkeypatch: pytest.MonkeyPatch, probe: Probe) -> None:
    from auto_ontology.semantic import attribute_descriptions

    def describe(*args: object) -> int:
        probe()
        return 1

    monkeypatch.setattr(
        attribute_descriptions,
        "fetch_attributes_to_describe",
        lambda database: [
            {"table_id": name, "term_name": "Order", "table_name": name}
            for name in "abcd"
        ],
    )
    monkeypatch.setattr(
        attribute_descriptions, "fetch_semantic_fk_ends", lambda database: []
    )
    monkeypatch.setattr(attribute_descriptions, "is_cancelled", lambda: False)
    monkeypatch.setattr(attribute_descriptions, "_describe_batch", describe)
    assert attribute_descriptions.describe_column_attributes("sales") == 4


Site = Callable[[pytest.MonkeyPatch, Probe], None]


@pytest.mark.parametrize(
    "site",
    [
        _schema_service,
        _pipeline,
        _semantic_fk,
        _attribute_descriptions,
    ],
    ids=lambda site: site.__name__.lstrip("_"),
)
def test_a_pool_runs_its_work_in_the_submitters_binding(
    monkeypatch: pytest.MonkeyPatch, site: Site
) -> None:
    recorder = Recorder()
    probe = Probe()
    before = context.refusals()
    with context.job(recorder, "compile"), provenance.source(*_SOURCE):  # type: ignore[arg-type]
        site(monkeypatch, probe)

    assert context.refusals() == before
    pooled = [
        thread for thread in recorder.threads if thread is not threading.main_thread()
    ]
    assert len(pooled) == 4, "every piece of work ran on a pool thread, bound"
    assert probe.sources == [_SOURCE] * 4
