# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The system's dashboard: chat answers that members saved as tiles.

One dashboard per system, shared by the members who may chat. A tile is an
answer that ran a query of the semantic layer: the question as its title,
the query's request, how the answer charted its rows, and the conversation
and message it came from. Its result is what the query returned when it last
ran, with the time and the build of the semantic project it ran on.

A tile's row is in RonDB (:mod:`auto_ontology.dal.dashboard`) and its result
a file (:mod:`auto_ontology.infra.dashboard_files`), which no RonDB
transaction covers, so the order of the steps is what keeps the two
consistent:

* A result is kept once its file is written; the tile's row names it after
  that, and the files the row no longer names are deleted last. A crash in
  between leaves the tile with the result it had.
* A tile is removed files first, then row, then files again, for a result
  whose refresh saw the row just before it went.

A refresh runs the tile's request again through the semantic layer, checked
as a question's query is (:meth:`SemanticChat.rerun
<auto_ontology.retrieval.semantic_chat.chat.SemanticChat.rerun>`), with no
model call: the chart is rebuilt from the new rows by the columns the
answer's chart was drawn from. A refresh the semantic layer refuses or
fails leaves the result as it was and records why, which marks the tile as
not current until a refresh succeeds.

One refusal takes the result away instead: a query that reads what is
personal data now. The app shows nobody the values of a column once it is
tagged ``PII``, and a kept result would go on showing them to every member
who may chat.

That check is also made, with no query, on every result this module hands
out (:func:`_checked`), so a result of before a tag is removed the next
time the dashboard is read, whoever reads it and whether or not anyone
refreshes. When it cannot be made (no served build, or names the semantic
layer does not list), no result is handed out unchecked: the tiles are
listed without one and say why (``withheld``), and their files stay.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from auto_ontology.dal import dashboard as dal
from auto_ontology.dal.types import new_id, utcnow
from auto_ontology.hopsworks.semantic_project import QueryRequest
from auto_ontology.infra import dashboard_files
from auto_ontology.retrieval.semantic_chat import plan
from auto_ontology.retrieval.semantic_chat.chat import (
    MAX_ROWS,
    UNSURE_OF_PERSONAL,
    PersonalDataRefused,
    QueryFailed,
    QueryRefused,
    SemanticChat,
)
from auto_ontology.retrieval.visualization.chart_specs import (
    build_chart_spec,
    recommendation_of,
)
from auto_ontology.retrieval.visualization.helpers import (
    parse_sql_response_to_dataframe,
)
from auto_ontology.retrieval.visualization.prompts import PlotRecommendation
from auto_ontology.server.chat import conversation_dal
from auto_ontology.server.chat.helpers import chart_in

logger = logging.getLogger(__name__)

#: Tiles the dashboard holds, at most. Counted before a tile is added, so
#: two members adding at the same moment may leave it one over.
MAX_TILES = 24
#: Queries of the semantic layer the dashboard runs at once in this app, the
#: first run of a new tile included.
REFRESHES = 2
#: How long a refresh waits for one of them, and for another refresh of the
#: same tile, before it is refused with 429.
REFRESH_WAIT_SECONDS = 20.0
RETRY_AFTER_SECONDS = 5
#: Characters of a title, at most.
TITLE_CHARS = 200

_TILE_KINDS = (plan.METRIC_QUERY, plan.LISTING)

_slots = threading.BoundedSemaphore(REFRESHES)
_tile_locks: dict[str, threading.Lock] = {}
_tile_locks_guard = threading.Lock()
_chat: SemanticChat | None = None


class DashboardError(Exception):
    """Why the dashboard refuses a request, with the HTTP status that says
    it; ``retry_after`` seconds when trying again later may pass."""

    def __init__(
        self, status: int, detail: str, *, retry_after: int | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.retry_after = retry_after


def chat() -> SemanticChat:
    """The semantic chat the dashboard runs its queries through, as the
    app's Hopsworks login; it asks no model."""
    global _chat
    if _chat is None:
        from auto_ontology.hopsworks.semantic_publish import system_project

        _chat = SemanticChat(open_project=system_project, write=None, cite=None)
    return _chat


def limits() -> dict[str, int]:
    return {"tiles": MAX_TILES, "rows": MAX_ROWS, "refreshes": REFRESHES}


# -- reading ----------------------------------------------------------------


def dashboard(caller: str, *, results: bool = True) -> dict[str, Any]:
    """The tiles, oldest first, as ``caller`` sees them, and the limits.
    Each result is checked against personal data first (:func:`_checked`).
    Without ``results`` no result file is read and nothing is checked."""
    rows = dal.list_tiles()
    owned = _owned(rows, caller)
    if results:
        tiles = [
            _view(row, owned, withheld=withheld) for row, withheld in _checked(rows)
        ]
    else:
        tiles = [_view(row, owned, results=False) for row in rows]
    return {"tiles": tiles, "limits": limits()}


def _owned(rows: Sequence[Mapping[str, Any]], caller: str) -> set[str]:
    """The conversations of ``rows`` that ``caller`` can still open."""
    ids = {row["conversation_id"] for row in rows if row["conversation_id"]}
    return conversation_dal.owned(ids, caller) if ids else set()


def _checked(
    rows: Sequence[Mapping[str, Any]],
) -> list[tuple[Mapping[str, Any], str | None]]:
    """Each tile of ``rows`` whose result may be handed out, as its row and
    ``None``, or must not be for now, as its row and why.

    The request of every tile that keeps a result is checked against what
    reads personal data in the build served now, with no query and no model
    call. One that reads personal data loses its result here, as on a
    refresh, and is given as its row is afterwards; a tile removed meanwhile
    is left out. When that cannot be told, for every tile or for one that
    names an entity of a build whose definition cannot be read, the result
    is withheld and its file stays.
    """
    if not any(row["result_file"] for row in rows):
        return [(row, None) for row in rows]
    try:
        personal, unsure = chat().personal_now()
    except QueryFailed as failed:
        why = _not_checked(str(failed))
        return [(row, why if row["result_file"] else None) for row in rows]
    checked: list[tuple[Mapping[str, Any], str | None]] = []
    for row in rows:
        withheld = None
        if row["result_file"]:
            request = QueryRequest.from_record(row["query"])
            refused = plan.personal_refusal(request, personal)
            if refused is not None:
                found = _withdraw(row["id"], refused)
                if found is None:
                    continue
                row = found
            elif plan.personal_refusal(request, unsure) is not None:
                withheld = _not_checked(UNSURE_OF_PERSONAL)
        checked.append((row, withheld))
    return checked


def _not_checked(why: str) -> str:
    return f"The result could not be checked against what reads personal data: {why}"


def _withdraw(tile_id: str, refused: str) -> dict[str, Any] | None:
    """Take away the result of a tile whose query reads personal data now,
    ``refused`` saying what it reads, and return its row as it is then;
    ``None`` when the tile is gone."""
    # The row first, so that nothing names the files while they go.
    dal.set_refresh_error(
        tile_id,
        f"This query reads personal data, which a tile does not show: {refused}. "
        "The result the tile had was removed",
        keep_result=False,
    )
    dashboard_files.files().remove_tile(tile_id)
    return dal.get_tile(tile_id)


def _one(row: Mapping[str, Any], owned: Collection[str]) -> dict[str, Any]:
    """The view of one tile with its result, checked as :func:`dashboard`
    checks every tile's. Raises :class:`DashboardError` 404 when the tile
    was removed meanwhile."""
    checked = _checked([row])
    if not checked:
        raise DashboardError(404, "Tile not found")
    [(row, withheld)] = checked
    return _view(row, owned, withheld=withheld)


def _view(
    row: Mapping[str, Any],
    owned: Collection[str],
    *,
    results: bool = True,
    withheld: str | None = None,
) -> dict[str, Any]:
    conversation = row["conversation_id"]
    # A conversation is its owner's alone: nobody else is told which one.
    available = conversation in owned
    view: dict[str, Any] = {
        "id": row["id"],
        "title": row["title"],
        "kind": row["kind"],
        "request": row["query"],
        "charted": row["chart"] is not None,
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "source": (
            {
                "conversation_id": conversation if available else None,
                "message_id": row["message_id"] if available else None,
                "available": available,
            }
            if conversation
            else None
        ),
        "refresh_error": (
            {"message": row["refresh_error"], "at": row["refresh_failed_at"]}
            if row["refresh_error"] is not None
            else None
        ),
        "withheld": withheld,
    }
    if results and withheld is None:
        view["result"] = _read(row)
    return view


def _read(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The tile's result, or ``None`` when none is kept or its file cannot
    be read: the tile then says so, and a refresh gives it one again."""
    if not row["result_file"]:
        return None
    try:
        return dashboard_files.files().read_result(row["id"], row["result_file"])
    except (OSError, ValueError) as error:
        # The error's type alone: its text may quote what the file holds.
        logger.warning(
            "Cannot read the result of tile %s: %s", row["id"], type(error).__name__
        )
        return None


def _tile(tile_id: str) -> dict[str, Any]:
    row = dal.get_tile(tile_id)
    if row is None:
        raise DashboardError(404, "Tile not found")
    return row


# -- running a tile's query ---------------------------------------------------


@contextmanager
def _slot(wait_seconds: float) -> Iterator[None]:
    """One of the :data:`REFRESHES` queries the dashboard runs at once."""
    if not _slots.acquire(timeout=max(wait_seconds, 0.0)):
        raise _busy()
    try:
        yield
    finally:
        _slots.release()


def _busy() -> DashboardError:
    return DashboardError(
        429,
        f"The dashboard is running {REFRESHES} queries already; try again shortly",
        retry_after=RETRY_AFTER_SECONDS,
    )


def _result(
    answer: Mapping[str, Any], plot: Mapping[str, Any] | None
) -> dict[str, Any]:
    """What a tile keeps of ``answer``, a query's answer as chat gives it."""
    record = answer["semantic_query"]
    # NaN and the infinities are not JSON: one in a row would fail every
    # response that carries the dashboard.
    rows = [
        {
            column: None
            if isinstance(value, float) and not math.isfinite(value)
            else value
            for column, value in row.items()
        }
        for row in json.loads(answer["sql_response_from_db"][0])
    ]
    return {
        "refreshed_at": utcnow().isoformat(),
        "build": record["build"],
        "columns": list(answer["sql_columns"]),
        "rows": rows,
        "chart": _chart(plot, rows),
        "semantic_query": record,
    }


def _chart(
    plot: Mapping[str, Any] | None, rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The chart of ``rows`` as ``plot`` draws it, or ``None`` when the tile
    is a table or the rows give the chart nothing to draw."""
    if not plot or not rows:
        return None
    try:
        frame = parse_sql_response_to_dataframe(rows)
        if frame is None or frame.empty:
            return None
        return build_chart_spec(frame, PlotRecommendation(**plot))
    except Exception as error:
        # The error's type alone: its text may quote a value of the rows.
        logger.warning("Could not chart a tile's result: %s", type(error).__name__)
        return None


# -- adding -------------------------------------------------------------------


def add_tile(conversation_id: str, message_id: str, caller: str) -> dict[str, Any]:
    """Save the answer ``message_id`` of ``caller``'s conversation as a tile
    and return it. Its query runs once, now, so the tile starts with a
    result of its own.

    Raises :class:`DashboardError`: 404 for a conversation or an answer the
    caller has none of, 422 for an answer that ran no query (from the
    documents alone, a refusal, a drafted metric awaiting confirmation), 409
    for an answer that is a tile already, a full dashboard, or a query the
    served build no longer accepts, 429 while the dashboard runs its other
    queries, and 502 when the semantic layer fails the query.
    """
    conversation = conversation_dal.get_conversation(conversation_id, caller)
    if conversation is None:
        raise DashboardError(404, "Conversation not found")
    messages = conversation["messages"]
    index = next((i for i, m in enumerate(messages) if m["id"] == message_id), None)
    if index is None:
        raise DashboardError(404, "No such answer in the conversation")
    source = _source_of(messages, index)
    semantic = _tile_query(messages[source])
    if dal.tile_of_message(message_id) is not None:
        raise DashboardError(409, "This answer is on the dashboard already")
    if dal.count_tiles() >= MAX_TILES:
        raise DashboardError(
            409,
            f"The dashboard holds {MAX_TILES} tiles, the most it can: remove one first",
        )
    try:
        with _slot(REFRESH_WAIT_SECONDS):
            ran = chat().rerun(semantic["request"], semantic["kind"])
    except PersonalDataRefused as refused:
        raise DashboardError(
            409,
            f"The answer's query reads personal data, which a tile does not show: "
            f"{refused}",
        ) from refused
    except QueryRefused as refused:
        raise DashboardError(
            409, f"The semantic layer no longer accepts the answer's query: {refused}"
        ) from refused
    except QueryFailed as failed:
        raise DashboardError(
            502, f"The answer's query could not be run: {failed}"
        ) from failed
    spec = _chart_of(messages[index + 1]) if index + 1 < len(messages) else None
    found = recommendation_of(spec, ran["sql_columns"]) if spec else None
    plot = found.model_dump() if found is not None else None
    tile_id = new_id()
    files = dashboard_files.files()
    name = files.write_result(tile_id, _result(ran, plot))
    try:
        row = dal.insert_tile(
            tile_id=tile_id,
            title=_question(messages, source),
            kind=semantic["kind"],
            query=semantic["request"],
            chart=plot,
            conversation_id=conversation_id,
            message_id=message_id,
            created_by=caller,
            result_file=name,
        )
    except BaseException:
        # No row will ever name the file.
        files.remove_tile(tile_id)
        raise
    return _view(row, {conversation_id})


def _source_of(messages: Sequence[Mapping[str, Any]], index: int) -> int:
    """The index of the answer whose query the answer at ``index`` shows:
    itself, or for a redraw the answer its ``refers_to`` names, through
    redraws of redraws. A redraw is a tile of that query, drawn as the
    redraw drew it. Raises :class:`DashboardError` 422 for a redraw whose
    answer is no longer in the conversation."""
    at = {message["id"]: i for i, message in enumerate(messages)}
    seen: set[int] = set()
    while True:
        semantic = messages[index].get("semantic_query")
        if not isinstance(semantic, dict) or semantic.get("kind") != plan.REDRAW:
            return index
        seen.add(index)
        target = at.get(str((semantic.get("refers_to") or {}).get("message_id")))
        if target is None or target in seen:
            raise DashboardError(
                422, "This answer redrew an answer the conversation no longer holds"
            )
        index = target


def _tile_query(answer: Mapping[str, Any]) -> dict[str, Any]:
    """The semantic query of ``answer``, a message, when it ran one that a
    tile can run again. Raises :class:`DashboardError` 422 otherwise."""
    semantic = answer.get("semantic_query")
    if answer.get("role") != "assistant" or not isinstance(semantic, dict):
        raise DashboardError(
            422, "Only an answer that ran a query of the semantic layer can be a tile"
        )
    kind = semantic.get("kind")
    if kind == "draft":
        raise DashboardError(
            422,
            "A drafted metric has no result until it is confirmed: add the answer "
            "it gives then",
        )
    if kind == plan.DOCUMENT:
        raise DashboardError(
            422,
            "This answer comes from the documents alone: it ran no query to refresh",
        )
    if (
        kind not in _TILE_KINDS
        or not semantic.get("request")
        or semantic.get("rows") is None
    ):
        raise DashboardError(
            422,
            "This answer ran no query of the semantic layer, so a tile would have "
            "nothing to refresh",
        )
    return semantic


def _question(messages: Sequence[Mapping[str, Any]], index: int) -> str:
    """The question the answer at ``index`` was given to, as a title."""
    for message in reversed(messages[:index]):
        if message.get("role") == "user":
            text = " ".join(str(message.get("content") or "").split())
            if len(text) > TITLE_CHARS:
                text = f"{text[: TITLE_CHARS - 1]}…"
            return text or "Untitled"
    return "Untitled"


def _chart_of(message: Mapping[str, Any]) -> dict[str, Any] | None:
    """The chart spec of ``message`` when it is an answer's chart, the
    message chat keeps right after the answer."""
    if message.get("role") != "assistant" or message.get("semantic_query"):
        return None
    return chart_in(str(message.get("content") or ""))


# -- refreshing, renaming, removing -------------------------------------------


def _lock_of(tile_id: str) -> threading.Lock:
    with _tile_locks_guard:
        return _tile_locks.setdefault(tile_id, threading.Lock())


def refresh_tile(tile_id: str, caller: str) -> dict[str, Any]:
    """Run the tile's query again and return the tile. Its result is
    replaced when the query ran; otherwise the tile keeps the result it had
    and its ``refresh_error`` says why, except that a query which reads
    personal data now leaves the tile with no result. A refresh that waited
    for another one of the same tile returns what that one left. The result
    returned is checked as :func:`dashboard` checks every tile's.

    Raises :class:`DashboardError`: 404 for no such tile, also when it was
    removed meanwhile, and 429 when the dashboard's other queries, or
    another refresh of this tile, did not end in
    :data:`REFRESH_WAIT_SECONDS`.
    """
    row = _tile(tile_id)
    seen = (row["result_file"], row["refresh_failed_at"])
    deadline = time.monotonic() + REFRESH_WAIT_SECONDS
    lock = _lock_of(tile_id)
    if not lock.acquire(timeout=REFRESH_WAIT_SECONDS):
        raise _busy()
    try:
        row = _tile(tile_id)
        if (row["result_file"], row["refresh_failed_at"]) == seen:
            with _slot(deadline - time.monotonic()):
                row = _refresh(row)
    finally:
        lock.release()
    # A failed refresh, or the one this waited for, may leave the result it
    # had, which no check of this refresh saw.
    return _one(row, _owned([row], caller))


def _refresh(row: Mapping[str, Any]) -> dict[str, Any]:
    tile_id = row["id"]
    files = dashboard_files.files()
    try:
        result = _result(chat().rerun(row["query"], row["kind"]), row["chart"])
    except PersonalDataRefused as refused:
        _withdraw(tile_id, str(refused))
    except QueryRefused as refused:
        dal.set_refresh_error(
            tile_id, f"The semantic layer no longer accepts this query: {refused}"
        )
    except QueryFailed as failed:
        dal.set_refresh_error(tile_id, f"The query could not be run: {failed}")
    else:
        name = files.write_result(tile_id, result)
        if not dal.set_result(tile_id, name):
            files.remove_tile(tile_id)
            raise DashboardError(404, "Tile not found")
        try:
            files.keep_only(tile_id, name)
        except OSError:
            logger.warning(
                "Could not delete the earlier results of tile %s",
                tile_id,
                exc_info=True,
            )
    return _tile(tile_id)


def rename_tile(tile_id: str, title: str, caller: str) -> dict[str, Any]:
    """Set the tile's title and return the tile without its result, which
    a rename does not check. Raises :class:`DashboardError` 404 for no such
    tile."""
    row = dal.rename_tile(tile_id, title)
    if row is None:
        raise DashboardError(404, "Tile not found")
    return _view(row, _owned([row], caller), results=False)


def remove_tile(tile_id: str) -> None:
    """Remove the tile and its results. Raises :class:`DashboardError` 404
    for no such tile."""
    files = dashboard_files.files()
    files.remove_tile(tile_id)
    removed = dal.delete_tile(tile_id)
    # A result whose refresh saw the row just before it went.
    files.remove_tile(tile_id)
    with _tile_locks_guard:
        _tile_locks.pop(tile_id, None)
    if not removed:
        raise DashboardError(404, "Tile not found")
