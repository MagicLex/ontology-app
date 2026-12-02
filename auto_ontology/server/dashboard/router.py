# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The system's dashboard: the chat answers its members saved as tiles
(:mod:`auto_ontology.server.dashboard.service`).

Every route asks for ``chat:use``: the members who may chat read the one
dashboard the system has and add, rename, refresh and remove its tiles, and
nobody else reads it, since a tile shows data. The routes are plain ``def``,
so FastAPI runs their RonDB, file and semantic-layer calls on a worker
thread.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

from auto_ontology.server.dashboard import service
from auto_ontology.server.identity import resolve_internal_user
from auto_ontology.server.responses import DashboardResponse, DashboardTileResponse

router = APIRouter()

_REFUSALS: dict[int | str, dict[str, Any]] = {
    404: {"description": "No such tile, conversation or answer"},
    429: {"description": "The dashboard runs its other queries; see `Retry-After`"},
}


class TileCreate(BaseModel):
    conversation_id: UUID = Field(
        ..., description="A conversation of the caller's own."
    )
    message_id: UUID = Field(
        ...,
        description=(
            "The answer to save: the message of that conversation that carries "
            "`semantic_query`."
        ),
    )


class TileUpdate(BaseModel):
    title: str = Field(..., min_length=1, max_length=service.TITLE_CHARS)

    @field_validator("title")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("a title has at least one character that is not a space")
        return value


def _refused(error: service.DashboardError) -> HTTPException:
    headers = (
        {"Retry-After": str(error.retry_after)}
        if error.retry_after is not None
        else None
    )
    return HTTPException(status_code=error.status, detail=error.detail, headers=headers)


def _caller(request: Request) -> str:
    return resolve_internal_user(request, required=True) or ""


@router.get("/dashboard", response_model=DashboardResponse)
def get_dashboard(request: Request, results: bool = True) -> dict[str, Any]:
    """The system's dashboard: its tiles, oldest first, and its limits.

    A tile is a chat answer that ran a query of the semantic layer: ``title``
    (the question), ``kind`` and ``request`` (the query), ``charted``
    (whether its rows are drawn as the answer's chart was), who added it and
    when, and ``source``, the conversation and message it came from:
    ``available`` is true, and the ids are given, only for the member who
    can still open that conversation, since a conversation is its owner's.
    ``result`` is what the query returned when it last ran: ``refreshed_at``,
    the ``build`` of the semantic project it ran on, ``columns``, ``rows``
    (the first 1000 at most), ``chart`` (a chart spec as chat's answers carry
    one, or null for a table) and ``semantic_query`` (the request, the SQL
    the semantic layer planned, and what it said of the run). ``result`` is
    null when none is kept. ``refresh_error`` is set when the last refresh
    was refused or failed: the result is then not current.

    Before a result is given, the tile's request is checked against what
    reads personal data in the build the semantic project serves now, with
    no query and no model call. A tile whose query reads a column tagged
    ``PII`` since it last ran loses its result, as a refresh refused for
    personal data does: ``result`` is null and ``refresh_error`` says so.
    When the check cannot be made (no served build, a semantic layer that
    does not answer, or, for a query that names an entity, a build whose
    definition cannot be read), no result is given: ``withheld`` says why,
    and the result is kept for when it can be checked.

    With ``results=false`` every ``result`` is null, no result file is read
    and nothing is checked: what the chat asks to know which answers are
    tiles.
    """
    return {"data": service.dashboard(_caller(request), results=results)}


@router.post(
    "/dashboard/tiles",
    response_model=DashboardTileResponse,
    status_code=201,
    responses={
        **_REFUSALS,
        409: {
            "description": (
                "The answer is a tile already, the dashboard is full, or the "
                "served build no longer accepts the answer's query"
            )
        },
        502: {"description": "The semantic layer failed the query"},
    },
)
def add_tile(body: TileCreate, request: Request) -> dict[str, Any]:
    """Save an answer of one of the caller's conversations as a tile.

    The answer has to have run a query of the semantic layer, a metric query
    or a listing: an answer from the documents alone, a refusal and a
    drafted metric awaiting confirmation are refused with 422. The tile takes
    the question as its title, the query's request, and the chart the answer
    was given, if any. The query runs once now, checked as a refresh checks
    it, and what it returns is the tile's first result; no model is asked.
    """
    try:
        tile = service.add_tile(
            str(body.conversation_id), str(body.message_id), _caller(request)
        )
    except service.DashboardError as error:
        raise _refused(error) from error
    return {"data": tile}


@router.patch(
    "/dashboard/tiles/{tile_id}",
    response_model=DashboardTileResponse,
    responses={404: _REFUSALS[404]},
)
def rename_tile(tile_id: UUID, body: TileUpdate, request: Request) -> dict[str, Any]:
    """Give a tile another title. Any member who may chat renames any
    tile. The tile is returned without its result (``result`` null)."""
    try:
        tile = service.rename_tile(str(tile_id), body.title, _caller(request))
    except service.DashboardError as error:
        raise _refused(error) from error
    return {"data": tile}


@router.delete(
    "/dashboard/tiles/{tile_id}", status_code=204, responses={404: _REFUSALS[404]}
)
def remove_tile(tile_id: UUID) -> Response:
    """Remove a tile and its result from the dashboard. The conversation it
    came from is kept. Any member who may chat removes any tile."""
    try:
        service.remove_tile(str(tile_id))
    except service.DashboardError as error:
        raise _refused(error) from error
    return Response(status_code=204)


@router.post(
    "/dashboard/tiles/{tile_id}/refresh",
    response_model=DashboardTileResponse,
    responses=_REFUSALS,
)
def refresh_tile(tile_id: UUID, request: Request) -> dict[str, Any]:
    """Run a tile's query again and return the tile.

    The request the tile keeps is checked against the build the semantic
    project serves now (its metrics and group-bys, and what reads personal
    data), planned and run by the semantic layer as the app's Hopsworks
    login. No model is asked: the chart is drawn again from the new rows, by
    the columns the answer's chart was drawn from.

    When the query ran, ``result`` is the new one and ``refresh_error`` is
    null. When the served build no longer accepts the query, or the semantic
    layer failed it, the answer is still 200: the tile keeps the result it
    had and ``refresh_error`` says why. A query that reads what is personal
    data now, a column tagged ``PII`` since the tile was saved, is refused
    too, and the result the tile had is removed: ``result`` is null. The
    result returned is checked as ``GET /api/dashboard`` checks it, and
    ``withheld`` when that check cannot be made. At most two of the
    dashboard's queries run at once; a refresh that waited 20 s for its turn
    answers 429.
    """
    try:
        tile = service.refresh_tile(str(tile_id), _caller(request))
    except service.DashboardError as error:
        raise _refused(error) from error
    return {"data": tile}
