# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The ontology's sources, as the catalog holds them.

The sources are set in the system's ``ontology.yaml`` and taken in by the
ingest job; each is a schema of the feature store's database.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from auto_ontology.dal.datasources import list_sources as list_catalog_sources

router = APIRouter()


@router.get("/sources")
def list_sources() -> list[dict[str, Any]]:
    """Each source the catalog holds: its schema, the database it is filed
    under, its number of tables and the ``ontology.yaml`` entry that selected
    it."""
    return list_catalog_sources()
