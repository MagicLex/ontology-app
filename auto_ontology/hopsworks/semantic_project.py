# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""A semantic project of the ``hopsworks`` client, as publication, the
mirror and chat use it (plans D40 to D43).

The client of HWORKS-3965 has the calls they need on ``SemanticProject``:
``validate(files=)`` with unsaved files, ``list_files``, ``read_file``,
``save_file(path, content, etag=)``, ``delete_file``, ``get_artifact``,
``apply_group_by`` and ``execute``, which answers what the gateway said
about a run beside its rows. A system's environment may hold a client from
before them; :class:`Project` then sends the same requests through the
client's REST connections (``hopsworks-ee`` ``SemanticLayerResource`` and
``SemanticSessionResource``, and the gateway's ``Api``). Everything else is
the client's own call in every version.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

#: The states of a build that is over (``SemanticBuild.status``).
FINAL = frozenset({"VALID", "INVALID", "FAILED"})
_PRECONDITION_FAILED = 412
_NOT_FOUND = 404
_JSON = "application/json"
_YAML = "application/yaml"

#: ``(method, path parts, **options) -> response``, as the client's
#: ``_send_request``.
Send = Callable[..., Any]
#: ``(method, resource, JSON body or None) -> (JSON answer, headers)``: a
#: request to the semantic gateway for this project, as the client's
#: ``SemanticLayerApi._gateway_request`` sends it. Raises for a refused one.
Gateway = Callable[[str, str, Mapping[str, Any] | None], tuple[Any, Mapping[str, str]]]


class FileChanged(Exception):
    """A save or a delete named a version of a file that is no longer the
    stored one (HTTP 412): someone else wrote it."""


@dataclass(frozen=True)
class Issue:
    level: str
    rule: str | None
    message: str | None
    file: str | None = None
    element: str | None = None

    def __str__(self) -> str:
        where = " ".join(part for part in (self.file, self.element) if part)
        head = " ".join(part for part in (self.level, self.rule) if part)
        return f"{head} {where}: {self.message}" if where else f"{head}: {self.message}"


@dataclass(frozen=True)
class Build:
    """A build, or what a validation found: ``id`` is ``None`` for a
    validation, which stores nothing."""

    id: int | None
    status: str
    issues: tuple[Issue, ...] = field(default_factory=tuple)

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.level == "ERROR"]


@dataclass(frozen=True)
class StoredFile:
    path: str
    etag: str | None
    content: str | None = None


def status_of(error: BaseException) -> int | None:
    """The HTTP status of an error of the client: its own, or its
    response's."""
    for owner in (error, getattr(error, "response", None)):
        code = getattr(owner, "status_code", None)
        if isinstance(code, int):
            return code
    return None


def _field(item: Any, name: str) -> Any:
    if isinstance(item, Mapping):
        return item.get(name)
    return getattr(item, name, None)


def _issue(item: Any) -> Issue:
    return Issue(
        level=str(_field(item, "level") or "ERROR").upper(),
        rule=_field(item, "rule"),
        message=_field(item, "message"),
        file=_field(item, "file"),
        element=_field(item, "element"),
    )


def _build(item: Any) -> Build:
    issues = _field(item, "issues") or ()
    found = _field(item, "id")
    return Build(
        int(found) if found is not None else None,
        str(_field(item, "status") or "").upper(),
        tuple(_issue(issue) for issue in issues),
    )


def _client_send() -> Send:
    from hopsworks_common import client

    return client._get_instance()._send_request


class Project:
    """``sdk``, a ``SemanticProject`` of the ``hopsworks`` client, with the
    calls of HWORKS-3965 whatever the client's version.

    ``send`` stands in for the client's REST connection, which is taken when
    a call needs it otherwise.
    """

    def __init__(
        self, sdk: Any, *, send: Send | None = None, gateway: Gateway | None = None
    ) -> None:
        self.sdk = sdk
        self._send = send
        self._gateway = gateway

    # -- what it is ---------------------------------------------------------

    @property
    def id(self) -> int:
        return int(self.sdk.id)

    @property
    def name(self) -> str:
        return str(self.sdk.name)

    @property
    def deployment_mode(self) -> str:
        return str(getattr(self.sdk, "deployment_mode", None) or "FOLLOW").upper()

    @property
    def current_build_id(self) -> int | None:
        found = getattr(self.sdk, "current_build_id", None)
        return int(found) if found is not None else None

    def _has(self, call: str) -> bool:
        return callable(getattr(self.sdk, call, None))

    def _request(self, method: str, *tail: Any, **options: Any) -> Any:
        send = self._send or _client_send()
        project = getattr(self.sdk, "project_id", None)
        if project is None:
            from hopsworks_common import client

            project = client._get_instance()._project_id
        path = ["project", project, "semantic", "projects", self.id, *tail]
        return send(method, path, **options)

    # -- definition files ---------------------------------------------------

    def validate(self, files: Mapping[str, str | None]) -> Build:
        """What a compile would find in the stored files with ``files`` laid
        over them, storing nothing."""
        if self._has("validate"):
            return _build(self.sdk.validate(files=dict(files)))
        return _build(
            self._request(
                "POST",
                "validate",
                headers={"content-type": _JSON},
                data=json.dumps({"files": dict(files)}),
            )
        )

    def list_files(self) -> list[StoredFile]:
        if self._has("list_files"):
            found = self.sdk.list_files()
        else:
            found = (self._request("GET", "files") or {}).get("files") or []
        return [StoredFile(str(_field(f, "path")), _field(f, "etag")) for f in found]

    def read_file(self, path: str) -> StoredFile | None:
        """The stored file at ``path``, ``None`` when there is none."""
        try:
            if self._has("read_file"):
                found = self.sdk.read_file(path)
                return StoredFile(path, found.etag, found.content)
            response = self._request("GET", "files", *path.split("/"), stream=True)
        except Exception as error:
            if status_of(error) == _NOT_FOUND:
                return None
            raise
        etag = (response.headers.get("ETag") or "").strip('"') or None
        return StoredFile(path, etag, response.content.decode("utf-8"))

    def save_file(self, path: str, content: str, etag: str | None) -> StoredFile:
        """Create the file (``etag`` ``None``) or replace the version
        ``etag`` names. Raises :class:`FileChanged` when that is not the
        stored one."""
        try:
            if self._has("save_file"):
                saved = self.sdk.save_file(path, content, etag=etag)
                return StoredFile(path, saved.etag, content)
            saved = self._request(
                "PUT",
                "files",
                *path.split("/"),
                headers={"content-type": _YAML, **_precondition(etag)},
                data=content.encode("utf-8"),
            )
        except Exception as error:
            if status_of(error) == _PRECONDITION_FAILED:
                raise FileChanged(f"{path} changed since it was read") from error
            raise
        return StoredFile(path, (saved or {}).get("etag"), content)

    def delete_file(self, path: str, etag: str) -> None:
        """Delete the version ``etag`` names. Raises :class:`FileChanged`
        when that is not the stored one."""
        try:
            if self._has("delete_file"):
                self.sdk.delete_file(path, etag)
                return
            self._request(
                "DELETE", "files", *path.split("/"), headers=_precondition(etag)
            )
        except Exception as error:
            if status_of(error) == _PRECONDITION_FAILED:
                raise FileChanged(f"{path} changed since it was read") from error
            raise

    # -- builds -------------------------------------------------------------

    def compile(self) -> Build:
        """Compile the stored files and wait for the build to end: ``VALID``,
        ``INVALID`` or ``FAILED``. Raises what the client raises when it
        cannot tell, such as a timeout: the outcome is then unknown."""
        try:
            return _build(self.sdk.compile(wait=True))
        except Exception as error:
            build = getattr(error, "build", None)
            if build is None:
                raise
            found = _build(build)
            issues = getattr(error, "issues", None)
            if issues and not found.issues:
                found = Build(found.id, found.status, tuple(_issue(i) for i in issues))
            return found

    def builds(self) -> list[Build]:
        """The retained builds, newest first, without their issues."""
        return [_build(build) for build in self.sdk.get_builds()]

    def build(self, build_id: int) -> Build:
        return _build(self.sdk.get_build(build_id))

    def promote(self, build_id: int) -> None:
        self.sdk.promote(build_id)

    def artifact(self, build_id: int) -> dict[str, Any]:
        """The compiled document of the valid build ``build_id``: its files
        and the relation of each semantic model."""
        if self._has("get_artifact"):
            return dict(self.sdk.get_artifact(build_id))
        send = self._send or _client_send()
        return dict(send("GET", ["semantic", "builds", build_id, "artifact"]) or {})

    # -- the gateway --------------------------------------------------------

    def serving_build(self) -> int | None:
        """The build the gateway answers this process from."""
        found = self.sdk.serving().build_id
        return int(found) if found is not None else None

    def refuses(self, metric: str) -> str | None:
        """Why the served build cannot answer one query of ``metric``, at
        most one row, or ``None`` when it does."""
        try:
            self.sdk.query(metrics=[metric], limit=1, dataframe_type="python")
        except Exception as error:
            return str(error) or type(error).__name__
        return None

    # -- questions ----------------------------------------------------------

    def metrics(self) -> list[GatewayMetric]:
        """The metrics of the served build. Raises what the client raises."""
        return [
            GatewayMetric(
                name=str(_field(found, "name")),
                label=_field(found, "label"),
                description=_field(found, "description"),
                type=str(_field(found, "type") or "").upper() or None,
            )
            for found in self.sdk.list_metrics()
            if _field(found, "name")
        ]

    def group_bys(self, metric: str | None) -> list[GroupBy]:
        """What ``metric`` can be grouped and filtered by in the served
        build, as the gateway names it; without a metric, what a query
        without metrics can list. Raises what the client raises, such as for
        an unknown metric."""
        return [
            GroupBy(
                name=str(_field(found, "name")),
                type=str(_field(found, "type") or "").upper(),
                label=_field(found, "label"),
                description=_field(found, "description"),
                grains=tuple(
                    str(grain).lower()
                    for grain in _field(found, "queryable_granularities") or ()
                ),
            )
            for found in self.sdk.group_bys([metric] if metric else None)
            if _field(found, "name")
        ]

    def plan(self, request: QueryRequest) -> str:
        """The SQL the served build plans for ``request``, which nothing
        runs. Raises what the client raises for a request the gateway
        refuses."""
        if request.apply_group_by or self._has("execute"):
            return str(self.sdk.sql(**request.kwargs()))
        answer, _ = self._gateway_call("POST", "sql", request.body())
        return str((answer or {}).get("sql") or "")

    def execute(self, request: QueryRequest) -> Execution:
        """Run ``request`` as this process's login, with what the gateway said
        about the run: the SQL that ran, the build, whether the result was
        cut, came from the cache or was read from an export. Raises what the
        client raises."""
        if self._has("execute"):
            found = self.sdk.execute(**request.kwargs(), dataframe_type="python")
            rows = list(_field(found, "rows") or [])
            return Execution(
                rows=rows,
                columns=list(rows[0]) if rows else list(request.columns()),
                sql=_field(found, "sql"),
                build_id=_int(_field(found, "build_id")),
                stale=_field(found, "stale"),
                truncated=_field(found, "truncated"),
                cache=_field(found, "cache"),
                served_from=_field(found, "served_from"),
            )
        answer, headers = self._gateway_call("POST", "query", request.body())
        answer = answer or {}
        columns = [str(c.get("name")) for c in answer.get("columns") or ()]
        return Execution(
            rows=[dict(zip(columns, row)) for row in answer.get("rows") or ()],
            columns=columns,
            sql=answer.get("sql"),
            build_id=_int(answer.get("buildId")),
            stale=answer.get("stale"),
            truncated=answer.get("truncated"),
            cache=_header(headers, "X-Semantic-Cache"),
            served_from=_header(headers, "X-Semantic-Served-From"),
        )

    def _gateway_call(
        self, method: str, resource: str, body: Mapping[str, Any] | None
    ) -> tuple[Any, Mapping[str, str]]:
        if self._gateway is not None:
            return self._gateway(method, resource, body)
        api = getattr(self.sdk, "_semantic_layer_api", None)
        if api is None:
            from hopsworks_common.core.semantic_layer_api import SemanticLayerApi

            api = SemanticLayerApi()
        response = api._gateway_request(
            method, self.sdk, resource, body=dict(body or {})
        )
        return response.json(), response.headers


@dataclass(frozen=True)
class GatewayMetric:
    """A metric of the served build, as the gateway lists it."""

    name: str
    label: str | None = None
    description: str | None = None
    type: str | None = None


@dataclass(frozen=True)
class GroupBy:
    """A name a query can group or filter by: ``CATEGORICAL``, ``TIME`` or
    ``ENTITY``. A ``TIME`` one takes one of its ``grains`` as a suffix, as
    ``metric_time__month``; none listed means any."""

    name: str
    type: str = "CATEGORICAL"
    label: str | None = None
    description: str | None = None
    grains: tuple[str, ...] = ()

    @property
    def time(self) -> bool:
        return self.type == "TIME"

    def accepts(self, qualified: str) -> bool:
        """Whether ``qualified`` names this group-by, with a grain or date
        part it takes when it is a time."""
        if qualified == self.name:
            return True
        base, _, last = qualified.rpartition("__")
        if base != self.name or not self.time:
            return False
        if last.startswith("extract_"):
            return True
        return last in self.grains if self.grains else last in _GRAINS


#: The grains a time group-by may name as a suffix.
_GRAINS = frozenset(
    "nanosecond microsecond millisecond second minute hour day week month "
    "quarter year".split()
)


@dataclass(frozen=True)
class QueryRequest:
    """A query of the semantic layer, by the names the gateway gives.

    ``filters`` are ``(group-by, operator, value)``, the gateway's
    structured filters, whose value is bound as a literal of the column's
    type; ``having`` are ``(metric, operator, value)``; an ``order_by`` that
    starts with ``-`` is descending; ``time_range`` bounds ``metric_time``,
    both ends inclusive and either may be ``None``. ``apply_group_by``
    ``False`` lists every row of a query without metrics instead of each
    combination of its group-bys once.
    """

    metrics: tuple[str, ...] = ()
    group_by: tuple[str, ...] = ()
    where: tuple[str, ...] = ()
    filters: tuple[tuple[str, str, Any], ...] = ()
    having: tuple[tuple[str, str, Any], ...] = ()
    order_by: tuple[str, ...] = ()
    limit: int | None = None
    time_range: tuple[str | None, str | None] | None = None
    apply_group_by: bool = True

    def columns(self) -> tuple[str, ...]:
        """The columns an answer has, as the gateway names them."""
        return (*self.group_by, *self.metrics)

    def names(self) -> list[str]:
        """Every group-by the request names, in its group-bys, filters and
        order, without grain or date part; its ``where`` texts are not
        parsed here."""
        found = [*self.group_by, *(f[0] for f in self.filters)]
        found += [
            name.lstrip("-")
            for name in self.order_by
            if name.lstrip("-") not in self.metrics
        ]
        return list(dict.fromkeys(found))

    def kwargs(self) -> dict[str, Any]:
        """The request as the client's ``query``, ``sql`` and ``execute``
        take it."""
        found: dict[str, Any] = {"metrics": list(self.metrics)}
        if self.group_by:
            found["group_by"] = list(self.group_by)
        if self.where:
            found["where"] = list(self.where)
        if self.filters:
            found["filters"] = [
                {"group_by": name, "op": op, "value": value}
                for name, op, value in self.filters
            ]
        if self.having:
            found["having"] = [
                {"metric": name, "op": op, "value": value}
                for name, op, value in self.having
            ]
        if self.order_by:
            found["order_by"] = list(self.order_by)
        if self.limit is not None:
            found["limit"] = self.limit
        if self.time_range is not None:
            found["time_range"] = {
                "start": self.time_range[0],
                "end": self.time_range[1],
            }
        if not self.apply_group_by:
            found["apply_group_by"] = False
        return found

    def body(self) -> dict[str, Any]:
        """The request as the gateway's ``query`` and ``sql`` routes read
        it (``hopsworks-ee`` ``Requests.query``)."""
        found: dict[str, Any] = {"metrics": list(self.metrics)}
        if self.group_by:
            found["groupBy"] = [_reference(name) for name in self.group_by]
        if self.where:
            found["where"] = list(self.where)
        if self.filters:
            found["filters"] = [
                {"groupBy": _reference(name), "op": op.upper(), "value": value}
                if value is not None
                else {"groupBy": _reference(name), "op": op.upper()}
                for name, op, value in self.filters
            ]
        if self.having:
            found["having"] = [
                {"metric": name, "op": op, "value": value}
                for name, op, value in self.having
            ]
        if self.order_by:
            found["orderBy"] = [
                {"name": name.lstrip("-"), "descending": name.startswith("-")}
                for name in self.order_by
            ]
        if self.limit is not None:
            found["limit"] = self.limit
        if self.time_range is not None:
            bounds = {"start": self.time_range[0], "end": self.time_range[1]}
            found["timeRange"] = {k: v for k, v in bounds.items() if v is not None}
        if not self.apply_group_by:
            found["applyGroupBy"] = False
        return found

    def record(self) -> dict[str, Any]:
        """The request as JSON-ready values, which :meth:`from_record` reads
        back."""
        return {
            "metrics": list(self.metrics),
            "group_by": list(self.group_by),
            "where": list(self.where),
            "filters": [
                {"group_by": name, "op": op, "value": value}
                for name, op, value in self.filters
            ],
            "having": [
                {"metric": name, "op": op, "value": value}
                for name, op, value in self.having
            ],
            "order_by": list(self.order_by),
            "limit": self.limit,
            "time_range": (
                None
                if self.time_range is None
                else {"start": self.time_range[0], "end": self.time_range[1]}
            ),
            "apply_group_by": self.apply_group_by,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> QueryRequest:
        bounds = record.get("time_range")
        return cls(
            metrics=tuple(record.get("metrics") or ()),
            group_by=tuple(record.get("group_by") or ()),
            where=tuple(record.get("where") or ()),
            filters=tuple(
                (str(f["group_by"]), str(f["op"]), f.get("value"))
                for f in record.get("filters") or ()
            ),
            having=tuple(
                (str(h["metric"]), str(h["op"]), h.get("value"))
                for h in record.get("having") or ()
            ),
            order_by=tuple(record.get("order_by") or ()),
            limit=record.get("limit"),
            time_range=(
                None if not bounds else (bounds.get("start"), bounds.get("end"))
            ),
            apply_group_by=bool(record.get("apply_group_by", True)),
        )


@dataclass(frozen=True)
class Execution:
    """The rows of a query, each keyed by column, and what the gateway said
    about the run; a value it did not send is ``None``. ``cache`` is
    ``hit``, ``miss`` or ``bypass``; ``served_from`` names an export the rows
    were read from."""

    rows: list[dict[str, Any]]
    columns: list[str]
    sql: str | None = None
    build_id: int | None = None
    stale: bool | None = None
    truncated: bool | None = None
    cache: str | None = None
    served_from: str | None = None


def _reference(name: str) -> dict[str, str]:
    """A qualified group-by name as the gateway's object: a trailing grain
    or date part is split off."""
    base, dunder, last = name.rpartition("__")
    if dunder and last.lower() in _GRAINS:
        return {"name": base, "grain": last.lower()}
    if dunder and last.lower().startswith("extract_"):
        return {"name": base, "datePart": last.lower().removeprefix("extract_")}
    return {"name": name}


def _int(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


def _header(headers: Mapping[str, str] | None, name: str) -> str | None:
    if not headers:
        return None
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None


def _precondition(etag: str | None) -> dict[str, str]:
    """``If-None-Match: *`` to create, ``If-Match`` to replace ``etag``."""
    if etag is None:
        return {"If-None-Match": "*"}
    if etag == "*":
        return {"If-Match": "*"}
    return {"If-Match": '"' + etag.strip('"') + '"'}
