# SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""API route handlers for the catalog and the suggested questions."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel

from auto_ontology.dal import custom_analyses as custom_analyses_dal
from auto_ontology.server.datasources import service as dal
from auto_ontology.server.pagination import LIMIT_QUERY, SKIP_QUERY
from auto_ontology.server.models import NodeUpdateResult
from auto_ontology.server.owners import enforce_edit_of, owner_from_body
from auto_ontology.server.responses import (
    CustomAnalysisPageResponse,
    DatabaseListResponse,
    SchemasPayload,
    TableColumnsPageResponse,
    TableListResponse,
)


class NodeUpdate(BaseModel):
    description: str | None = None
    sample_values: list[str] | None = None
    description_certified: bool | None = None
    owner_id: str | None = None


router = APIRouter()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _count_payload(data: object) -> dict:
    if isinstance(data, list):
        return {"data": data, "count": len(data)}
    return {"data": data, "count": 1}


# ---------------------------------------------------------------------------
# Catalog lazy tree (/api/schemas, /api/tables, /api/columns)
# ---------------------------------------------------------------------------


@router.get("/schemas/{db_id}", response_model=SchemasPayload | None)
def list_schemas_by_database(db_id: str) -> dict:
    """Schemas for a database."""
    result = dal.fetch_schemas_for_database(db_id, zone_ids=None)
    return result


@router.get("/tables/{schema_id}", response_model=TableListResponse)
def list_tables_by_schema(
    schema_id: str,
    database_name: str | None = Query(
        default=None,
        description=(
            "Accepted for API compatibility and ignored — schema ids are "
            "globally unique, so the database is already implied."
        ),
    ),
) -> dict:
    """Tables under a schema (lazy tree)."""
    rows = dal.fetch_tables_for_schema(
        schema_id, database_name=database_name, zone_ids=None
    )
    return _count_payload(rows)


@router.get("/columns/{table_id}", response_model=TableColumnsPageResponse)
def list_columns_by_table(
    table_id: str,
    skip: int = SKIP_QUERY,
    limit: int | None = LIMIT_QUERY,
) -> dict:
    """Columns for a table.

    Columns come back ordered by ordinal position, and *skip*/*limit* select
    one page of that order; ``total`` reports how many the table has in full,
    so a pager knows when to stop asking. Omitting *limit* returns every
    column, which is what the lazy catalog tree loads.
    """
    # `fetch_columns_for_table` returns None only when the table is missing —
    # falling back to an empty envelope keeps the response shape
    # `{data: {columns: [...]}, count: 1}` instead of `data: null`, which
    # crashes callers (e.g. `frontend/api/datasources.ts`) that read
    # `envelope.columns` unconditionally.
    result = dal.fetch_columns_for_table(table_id, skip=skip, limit=limit) or {
        "columns": []
    }
    columns = result.get("columns") or []
    # `len(columns)` only equals the table's full count when neither paging
    # argument was given — a `skip` alone (no `limit`) still returns a
    # partial read, so it needs the same separate count query.
    total = (
        dal.count_columns_for_table(table_id)
        if skip or limit is not None
        else len(columns)
    )
    # `columns_count` describes the table, not the page: the envelope would
    # otherwise carry two numbers for the same thing that disagree as soon as
    # a page is requested (see `mergeTable` in
    # `frontend/lib/data/datasource-tree-merge.ts`, which maxes them together).
    return {**_count_payload({**result, "columns_count": total}), "total": total}


# ---------------------------------------------------------------------------
# Datasource routes (/api/datasources)
# ---------------------------------------------------------------------------


@router.get("/datasources/dbs", response_model=DatabaseListResponse)
def list_databases() -> dict:
    """Databases in the catalog."""
    rows = dal.fetch_databases(zone_ids=None)
    return _count_payload(rows)


# ---------------------------------------------------------------------------
# Custom analyses (/api/custom-analyses)
# ---------------------------------------------------------------------------


@router.get("/custom-analyses", response_model=CustomAnalysisPageResponse)
def list_custom_analyses(
    query: str | None = Query(
        default=None,
        description="Case-insensitive substring filter on the analysis name.",
    ),
    skip: int = SKIP_QUERY,
    limit: int | None = LIMIT_QUERY,
) -> dict:
    """The questions the ontology suggested, with their ``origin``, ``state``
    and ``structured_query``; a rejected one is left out. *query*, when
    given, keeps the analyses whose name contains it (case-insensitive).

    Analyses come back ordered by name, and *skip*/*limit* select one page of
    that order; ``total`` counts every match, so a caller knows when to stop
    asking. Omitting *limit* returns every matching analysis.
    """
    rows = custom_analyses_dal.list_custom_analyses(
        search=query, skip=skip, limit=limit
    )
    # The count is a second read, so it is worth skipping for the request that
    # asked for everything: a whole unpaged list already is its own total.
    total = (
        custom_analyses_dal.count_custom_analyses(search=query)
        if skip or limit is not None
        else len(rows)
    )
    return {**_count_payload(rows), "total": total}


# ---------------------------------------------------------------------------
# Node property update (/api/nodes/{node_id})
# ---------------------------------------------------------------------------


@router.patch(
    "/nodes/{node_id}",
    response_model=NodeUpdateResult | None,
    # The body echoes only the properties the patch actually sent, so the
    # model's other fields must not be filled in with nulls that the handler
    # never returned — this keeps the response byte-identical to before it was
    # typed.
    response_model_exclude_unset=True,
)
def update_node(
    request: Request,
    node_id: str = Path(
        description="Id of any catalog node — a Database, Schema, Table or Column."
    ),
    body: NodeUpdate = ...,
) -> dict:
    """Update mutable properties of any catalog node."""
    props = body.model_dump(exclude_none=True)
    subject = enforce_edit_of(request, node_id, f"Node {node_id!r} not found")
    if "owner_id" in body.model_fields_set:
        props["owner_id"] = owner_from_body(body.owner_id, subject.permission)
    try:
        result = dal.update_node_properties(node_id, props)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result
