# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The names the served build offers, as the gateway gives them, cached per
build: its metrics, each metric's group-bys (one metric per call: a call
with several answers only what they all share), what a query without
metrics can list, and from the build's artifact the columns each entity and
dimension is over. A build is immutable, so an entry is never stale; the cache keeps the
last few builds."""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

from auto_ontology.hopsworks.semantic_mirror import (
    computed_metrics,
    dimension_columns,
    entity_columns,
)
from auto_ontology.hopsworks.semantic_project import GatewayMetric, GroupBy, Project

#: Builds whose names are kept.
KEEP_BUILDS = 3


class ServedNames:
    """Safe to share between threads; two may ask the gateway for the same
    entry at once."""

    def __init__(self, keep: int = KEEP_BUILDS) -> None:
        self._keep = keep
        self._lock = threading.Lock()
        self._builds: OrderedDict[int, _Build] = OrderedDict()

    def _build(self, build: int) -> _Build:
        with self._lock:
            found = self._builds.get(build)
            if found is None:
                found = self._builds[build] = _Build()
                while len(self._builds) > self._keep:
                    self._builds.popitem(last=False)
            self._builds.move_to_end(build)
            return found

    def metrics(self, project: Project, build: int) -> list[GatewayMetric]:
        """The metrics of ``build``, which ``project`` serves. Raises what
        the client raises."""
        cached = self._build(build)
        if cached.metrics is None:
            cached.metrics = project.metrics()
        return cached.metrics

    def group_bys(
        self, project: Project, build: int, metric: str | None
    ) -> list[GroupBy]:
        """What ``metric`` can be grouped by in ``build``; with ``None``,
        what a query without metrics can list. Raises what the client
        raises."""
        cached = self._build(build)
        if metric not in cached.group_bys:
            cached.group_bys[metric] = project.group_bys(metric)
        return cached.group_bys[metric]

    def entities(self, project: Project, build: int) -> dict[str, set[tuple[int, str]]]:
        """Each entity of ``build`` to the ``(feature group id, lower-cased
        column)`` it is over (:func:`~auto_ontology.hopsworks.semantic_mirror.entity_columns`).
        Raises what the client raises for the build's artifact."""
        cached = self._build(build)
        if cached.entities is None:
            cached.entities = entity_columns(self._artifact(project, build, cached))
        return cached.entities

    def dimensions(
        self, project: Project, build: int
    ) -> dict[str, set[tuple[int, str]]]:
        """Each dimension of ``build``, by entity and name, to the ``(feature
        group id, column)`` it reads
        (:func:`~auto_ontology.hopsworks.semantic_mirror.dimension_columns`).
        Raises what the client raises for the build's artifact."""
        cached = self._build(build)
        if cached.dimensions is None:
            cached.dimensions = dimension_columns(
                self._artifact(project, build, cached)
            )
        return cached.dimensions

    def computed(self, project: Project, build: int) -> dict[tuple[str, str, str], str]:
        """Each simple metric of ``build`` without a filter, by what it
        computes (:func:`~auto_ontology.hopsworks.semantic_mirror.computed_metrics`).
        Raises what the client raises for the build's artifact."""
        cached = self._build(build)
        if cached.computed is None:
            cached.computed = computed_metrics(self._artifact(project, build, cached))
        return cached.computed

    @staticmethod
    def _artifact(project: Project, build: int, cached: _Build) -> dict[str, Any]:
        if cached.artifact is None:
            cached.artifact = project.artifact(build)
        return cached.artifact


class _Build:
    def __init__(self) -> None:
        self.metrics: list[GatewayMetric] | None = None
        self.group_bys: dict[str | None, list[GroupBy]] = {}
        self.artifact: dict[str, Any] | None = None
        self.entities: dict[str, set[tuple[int, str]]] | None = None
        self.dimensions: dict[str, set[tuple[int, str]]] | None = None
        self.computed: dict[tuple[str, str, str], str] | None = None
