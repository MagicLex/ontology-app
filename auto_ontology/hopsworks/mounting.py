# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What the ontology keeps of the ``pii`` keyword it sets on a feature group
(:class:`StoredMarks`), and the client's data source and feature class, for
the mounts of :mod:`auto_ontology.hopsworks.mount`. The sources stage mounts
the system's tables (:mod:`auto_ontology.hopsworks.sources_stage`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from auto_ontology.hopsworks.mount import Mount

_PII_KEYWORD_SET = "pii_keyword_set"


class Marks(Protocol):
    """Which feature groups carry the ``pii`` keyword because the ontology set it."""

    def ours(self, mount: Mount) -> bool: ...

    def record(self, mount: Mount, ours: bool) -> None: ...


class StoredMarks:
    """:class:`Marks` in the store's configuration, one key per feature group."""

    def ours(self, mount: Mount) -> bool:
        from auto_ontology.dal.settings import get_configuration

        return get_configuration(_key(mount)) == "true"

    def record(self, mount: Mount, ours: bool) -> None:
        from auto_ontology.dal.settings import set_configuration

        set_configuration(_key(mount), "true" if ours else "false")


def _key(mount: Mount) -> str:
    return f"{_PII_KEYWORD_SET}:{mount.name}:{mount.version}"


def data_source(feature_store: Any, name: str) -> Any:
    """The data source ``name`` of ``feature_store``.

    Raises ``LookupError`` when there is none: the client answers a missing
    name with an empty data source, not an error.
    """
    found = feature_store.get_data_source(name)
    if getattr(found, "storage_connector", None) is None:
        raise LookupError(f"data source {name!r} does not exist in this project")
    return found


def feature_class() -> Callable[..., Any]:
    """The ``hopsworks`` client's feature, which :class:`Mounter` builds."""
    from hsfs.feature import Feature

    return Feature
