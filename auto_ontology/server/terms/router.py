# SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""API route handlers for semantic Terms."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field

from auto_ontology.dal import metrics as metrics_dal
from auto_ontology.dal import terms as terms_dal
from auto_ontology.dal.owners import CATALOG_EDIT
from auto_ontology.server import graph_binding
from auto_ontology.server.identity import resolve_internal_user
from auto_ontology.server.owners import enforce_edit_of, owner_from_body
from auto_ontology.server.pagination import LIMIT_QUERY, SKIP_QUERY
from auto_ontology.server.terms import service as term_service
from auto_ontology.server.responses import (
    ColumnAttributePageResponse,
    ColumnAttributePatchResponse,
    TermDetailResponse,
    TermMetricsResponse,
    TermResponse,
    TermsPageResponse,
)

router = APIRouter()
logger = logging.getLogger(__name__)


class TermUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    description: str | None = None
    name_certified: bool | None = None
    description_certified: bool | None = None
    owner_id: str | None = None


class ColumnAttributeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    description: str | None = None
    sample_values: list[str] | None = None
    certified: bool | None = None


@router.get("/terms", response_model=TermsPageResponse)
def list_terms(
    query: str | None = Query(
        default=None,
        description="Case-insensitive substring filter on the term name.",
    ),
    skip: int = SKIP_QUERY,
    limit: int | None = LIMIT_QUERY,
    view: Literal["glossary", "data"] | None = Query(
        default=None,
        description=(
            "glossary: the Terms a document made or defines, or a person "
            "edited or certified; data: the Terms that only stand for a "
            "table. Every Term without."
        ),
    ),
) -> dict:
    """Return Term nodes.

    *query*, when given, filters to terms whose name contains it
    (case-insensitive). *view* keeps the organisation's glossary or the
    Terms from data that only stand for a table; each Term says which it
    is (``glossary``), and ``view_totals`` how many each view holds under
    the same filter.

    Terms come back ordered by name, and *skip*/*limit* select one page of
    that order; ``total`` reports how many match in full, so a caller knows
    when to stop asking. Omitting *limit* returns every matching term.

    Each returned term carries its resolved ``zones``, so the Terms list
    and the Exploration graph can render Zone chips from this single
    response without a separate per-page zones request.

    ``column_attribute_counts``, ``metric_counts`` and ``related_counts`` are
    per-term breakdowns (``[{term_id, count}, ...]``) that let the Terms list
    render per-card badges without an N+1 fetch, and cover the terms on this
    page (see ``service.list_terms_page``). The underlying ColumnAttributes and
    metrics are fetched separately, only for the focused Term, via
    ``/terms/{term_id}/column-attributes`` and ``/terms/{term_id}/metrics``
    below: this endpoint stays counts-only so the Terms list never pulls
    nodes it won't show.
    """
    return term_service.list_terms_page(
        zone_ids=None, search=query, skip=skip, limit=limit, view=view
    )


@router.get(
    "/terms/{term_id}/column-attributes", response_model=ColumnAttributePageResponse
)
def list_term_column_attributes_by_id(
    term_id: str,
    skip: int = SKIP_QUERY,
    limit: int | None = LIMIT_QUERY,
) -> dict:
    """Return ColumnAttribute nodes for a single Term.

    Attributes come back ordered by name, and *skip*/*limit* select one page
    of that order. ``count`` is the length of ``data`` (this page), ``total``
    the number of attributes the term has in full.

    Each attribute includes ``primary_column`` and ``referenced_columns``
    (catalog path ids + names) for navigation from the detail page.
    """
    attrs = terms_dal.fetch_column_attributes_by_term_id(
        term_id, zone_ids=None, skip=skip, limit=limit
    )
    # `len(attrs)` only equals the term's full count when neither paging
    # argument was given — a `skip` alone (no `limit`) still returns a
    # partial read, so it needs the same separate count query.
    total = (
        terms_dal.count_column_attributes_by_term_id(term_id, zone_ids=None)
        if skip or limit is not None
        else len(attrs)
    )
    return {"data": attrs, "count": len(attrs), "total": total}


@router.patch(
    "/terms/{term_id}/column-attributes/{attr_id}",
    response_model=ColumnAttributePatchResponse,
)
def update_column_attribute(
    request: Request,
    term_id: str,
    body: ColumnAttributeUpdate,
    attr_id: str = Path(description="ColumnAttribute id."),
) -> dict:
    """Update ColumnAttribute name/description/sample_values and refresh embeddings.

    ``sample_values`` are persisted on the owning Column and also refresh that
    Column's data-VDB embedding (same behaviour as catalog column edit).
    """
    patch = body.model_dump(exclude_unset=True)
    enforce_edit_of(request, attr_id, "ColumnAttribute not found")
    if not patch:
        raise HTTPException(
            status_code=422, detail="No ColumnAttribute fields to update"
        )

    name = patch.get("name")
    if isinstance(name, str):
        name = name.strip()
    if "name" in patch and not name:
        raise HTTPException(
            status_code=422, detail="Column attribute name cannot be blank"
        )

    try:
        row = term_service.update_column_attribute(
            term_id,
            attr_id,
            name=name if isinstance(name, str) else None,
            description=patch.get("description"),
            sample_values=patch.get("sample_values"),
            certified=patch.get("certified"),
            modified_by=resolve_internal_user(request, required=False),
            touch=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="ColumnAttribute not found")

    return {
        "data": {
            "id": row["id"],
            "name": row["name"],
            "description": row.get("description"),
            "sample_values": row.get("sample_values"),
            "certified": row.get("certified", False),
        },
        # The owning Term's aggregate badge depends on this attribute's flag,
        # so hand back the recomputed value rather than making the client
        # re-derive it (see terms_dal.get_term_certification).
        "term_certification": terms_dal.get_term_certification(term_id),
    }


@router.get("/terms/{term_id}/metrics", response_model=TermMetricsResponse)
def list_term_metrics(term_id: str) -> dict:
    """Return the metrics and dimensions the semantic project serves over a
    Term's tables.

    ``metrics`` are the served build's metrics that read one of the tables
    representing the Term or one of their columns; ``dimensions`` are those
    tables' columns with a group-by, such as ``order__status``. Both are
    empty for a Term the build does not reach, or an unknown one.
    """
    return {"data": metrics_dal.fetch_term_metrics(term_id)}


@router.patch("/terms/{term_id}", response_model=TermResponse)
def update_term(request: Request, term_id: str, body: TermUpdate) -> dict:
    """Update a Term."""
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(status_code=422, detail="No Term fields to update")

    enforce_edit_of(request, term_id, "Term not found")
    set_owner = "owner_id" in patch
    owner_id = (
        owner_from_body(patch.get("owner_id"), CATALOG_EDIT) if set_owner else None
    )

    name = patch.get("name")
    if isinstance(name, str):
        name = name.strip()
    if "name" in patch and not name:
        raise HTTPException(status_code=422, detail="Term name cannot be blank")

    row = terms_dal.update_term(
        term_id,
        name=name if isinstance(name, str) else None,
        description=patch.get("description"),
        name_certified=patch.get("name_certified"),
        description_certified=patch.get("description_certified"),
        owner_id=owner_id,
        set_owner=set_owner,
        modified_by=resolve_internal_user(request, required=False),
        touch=True,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Term not found")

    # Certification flags carry no embedding content; only name/description
    # changes need a VDB refresh.
    content_changed = "name" in patch or "description" in patch
    name_changed = (
        content_changed and (row.get("old_name") or "").strip() != row["name"].strip()
    )

    if content_changed:
        graph_binding.after_commit(lambda: _refresh_vectors(term_id, name_changed))

    return {
        "data": {
            "id": row["id"],
            "name": row["name"],
            "description": row.get("description"),
            "name_certified": row.get("name_certified", False),
            "description_certified": row.get("description_certified", False),
            "owner_id": row.get("owner_id"),
            "certification": terms_dal.get_term_certification(term_id),
        }
    }


def _refresh_vectors(term_id: str, name_changed: bool) -> None:
    try:
        term_service.refresh_term_vectors(term_id, refresh_dependent_attrs=name_changed)
    except Exception:
        logger.warning(
            "Failed to refresh Term embeddings for %r", term_id, exc_info=True
        )


@router.get("/terms/{term_id}", response_model=TermDetailResponse)
def get_term(term_id: str) -> dict:
    """Return a single Term node by id, including zones and related terms."""
    term = terms_dal.get_full_term_by_id(term_id, zone_ids=None)
    if term is None:
        raise HTTPException(status_code=404, detail="Term not found")
    term["related_terms"] = terms_dal.fetch_related_terms(term_id, zone_ids=None)
    return {"data": term}
