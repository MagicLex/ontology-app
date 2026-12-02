# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""A metric drafted for a question no metric answers (plan D43).

In the chat turn, the draft is checked against the personal-data rule
(plan D46, revised for keys) and validated as an unsaved file
``models/drafted/<name>.yml`` over the stored ones; nothing is saved, since
a saved file is compiled by the next background check (fact 9). A draft the
layer accepts only with an ``UNSUPPORTED`` warning is refused, since its
queries would be. The accepted draft is stored in RonDB for its asker.

Its confirmation (:func:`confirm`) saves the file with ``If-None-Match: *``
and compiles. ``INVALID`` deletes the file again when its ETag is still the
one saved, compiles once more and fails with the layer's message; ``VALID``
in ``FOLLOW`` waits until the gateway serves a build that holds the metric
and answers the question; in ``PINNED`` the draft waits for a Data owner to
promote the build in Hopsworks. A confirmation can be repeated after a lost
connection: a draft confirmed already answers as it ended, and one whose
confirmation stopped half way resumes from the stored file.

One draft is validated or confirmed at a time per system, under the
``metric_draft`` lease; a validation the layer turns away as busy (HTTP 429)
is tried again after a growing pause.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import sqlglot
import sqlglot.expressions as exp
import yaml

from auto_ontology.dal import schema as s
from auto_ontology.hopsworks.semantic_bridge import valid_name
from auto_ontology.hopsworks.semantic_mirror import DRAFTED, computation
from auto_ontology.hopsworks.semantic_project import (
    FINAL,
    Build,
    FileChanged,
    GroupBy,
    Project,
    status_of,
)
from auto_ontology.retrieval.semantic_chat.plan import (
    DraftMetric,
    Personal,
    same_as,
    template_names,
)

logger = logging.getLogger(__name__)

#: The lease that lets one draft at a time be validated or confirmed.
LEASE = "metric_draft"
#: Seconds a validation waits for another draft's turn.
VALIDATE_WAIT_SECONDS = 30.0
#: Seconds a confirmation waits for another draft's turn.
CONFIRM_WAIT_SECONDS = 20.0
#: Validations turned away as busy before the draft is given up.
BUSY_ATTEMPTS = 4
_BUSY = 429
#: How long a compile whose outcome is unknown is waited for.
OUTCOME_WAIT_SECONDS = 180.0
#: How long a valid build may take to be served: the gateway keeps a
#: caller's view of a project for up to a minute (plan fact 4).
SERVING_WAIT_SECONDS = 90.0
POLL_SECONDS = 5.0
AGGREGATIONS = ("sum", "count", "count_distinct", "min", "max", "average")
TYPES = ("simple", "ratio", "derived")


@dataclass
class Clock:
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], float] = time.monotonic


def path_of(name: str) -> str:
    return f"{DRAFTED}{name}.yml"


def digest(text: str) -> str:
    """The sha256 of ``text``'s bytes, which is the ETag the semantic layer
    gives the file once saved."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def definition(draft: DraftMetric) -> dict[str, Any]:
    """``draft`` as one entry of a dbt ``metrics:`` list: a simple metric
    carries its own aggregation, so it edits no semantic model (plan fact
    7)."""
    found: dict[str, Any] = {
        "name": draft.name,
        "label": draft.label,
        "description": draft.description,
        "type": draft.type,
    }
    if draft.type == "simple":
        aggregation: dict[str, Any] = {
            "semantic_model": draft.semantic_model,
            "agg": draft.agg,
        }
        if draft.agg_time_dimension:
            aggregation["agg_time_dimension"] = draft.agg_time_dimension
        found["type_params"] = {
            "expr": draft.expr,
            "metric_aggregation_params": aggregation,
        }
    elif draft.type == "ratio":
        found["type_params"] = {
            "numerator": draft.numerator,
            "denominator": draft.denominator,
        }
    else:
        found["type_params"] = {
            "expr": draft.expr,
            "metrics": [{"name": name} for name in draft.metrics],
        }
    if draft.filter:
        found["filter"] = draft.filter
    return found


def render(draft: DraftMetric) -> str:
    """The definition file of ``draft``."""
    return yaml.safe_dump(
        {"metrics": [definition(draft)]}, sort_keys=False, allow_unicode=True
    )


def words(draft: DraftMetric) -> str:
    """``draft`` in a sentence."""
    head = f"{draft.label} ({draft.name})"
    if draft.type == "simple":
        agg = (draft.agg or "").replace("_", " ")
        text = f"{head}: the {agg} of {draft.expr} over {draft.semantic_model}"
        if draft.agg_time_dimension:
            text += f", in time by {draft.agg_time_dimension}"
    elif draft.type == "ratio":
        text = f"{head}: {draft.numerator} divided by {draft.denominator}"
    else:
        text = f"{head}: {draft.expr}, of the metrics {', '.join(draft.metrics)}"
    if draft.filter:
        text += f", only where {draft.filter}"
    return text + "."


def _expression_columns(expr: str, columns: Sequence[str]) -> list[str]:
    """The columns of ``columns`` an expression reads."""
    known = {column.lower(): column for column in columns}
    try:
        tree = sqlglot.parse_one(expr, read="trino")
    except (sqlglot.errors.SqlglotError, ValueError):
        return [column for low, column in known.items() if low in expr.lower()]
    return sorted(
        {
            known[c.name.lower()]
            for c in tree.find_all(exp.Column)
            if c.name.lower() in known
        }
    )


#: What to do with a draft a listed metric computes already. The asker of
#: a count is not told it: that metric counts more than was asked for.
QUERY_IT = "query it, with the question's filters, instead of drafting one"
ALREADY = "computes this already"


def refusal(
    draft: DraftMetric,
    *,
    tables: Sequence[Mapping[str, Any]],
    metrics: set[str],
    personal: Personal,
    computed: Mapping[tuple[str, str, str], str] | None = None,
    served: Sequence[GroupBy] | None = None,
) -> str | None:
    """Why ``draft`` cannot be offered, before the layer is asked: its
    shape, its name, what it reads, a filter by what the layer does not
    serve, or a served metric that computes it already. Worded for the
    model's repair and for the asker alike: of personal data it names the
    column, never a value. ``tables`` are the semantic models it may read
    (:func:`~auto_ontology.dal.metrics.fetch_semantic_context`), ``metrics``
    the served build's, ``personal`` the group-bys over personal data,
    ``computed`` the served simple metrics by
    :func:`~auto_ontology.hopsworks.semantic_mirror.computation`, ``served``
    the group-bys the layer lists, by which a filter is told apart from one
    no query can express.

    A column tagged PII is read only as the distinct count of its own
    table's key, which reveals no value (plan D46 revised); never inside an
    expression, a filter or a time path.
    """
    if draft.type not in TYPES:
        return f"a drafted metric is simple, ratio or derived, not {draft.type!r}"
    if not valid_name(draft.name) or draft.name != draft.name.lower():
        return f"{draft.name!r} is not a name the semantic layer accepts"
    if draft.name in metrics:
        return f"the semantic project has a metric named {draft.name} already"
    named = [*template_names([draft.filter or ""]), draft.agg_time_dimension or ""]
    for name in named:
        if name and personal.covers(name):
            return f"it filters or times by {name}, which reads personal data"
    if draft.type == "ratio":
        missing = [m for m in (draft.numerator, draft.denominator) if m not in metrics]
        if missing:
            return f"a ratio of metrics the project lacks: {missing}"
        if draft.numerator == draft.denominator:
            return (
                f"a ratio of {draft.numerator} over itself is 1 whatever its filter, "
                "since a ratio's filter applies to numerator and denominator alike; "
                "a share of a subset is a simple metric, the average of a CASE WHEN "
                "expression that is 1 for the subset and 0 otherwise"
            )
        return None
    if draft.type == "derived":
        missing = [m for m in draft.metrics if m not in metrics]
        if missing or not draft.metrics or not draft.expr:
            return f"a derived metric of metrics the project lacks: {missing}"
        return None
    if draft.agg not in AGGREGATIONS:
        return (
            f"a drafted metric aggregates with {', '.join(AGGREGATIONS[:-1])} or "
            f"{AGGREGATIONS[-1]}, not {draft.agg!r}"
        )
    if not draft.semantic_model:
        return "a simple metric names the semantic model whose rows it measures"
    table = next(
        (t for t in tables if t.get("semantic_model") == draft.semantic_model), None
    )
    if table is None:
        return f"{draft.semantic_model!r} is not a semantic model shown"
    if not draft.expr:
        return "a simple metric needs an expression"
    columns = table.get("columns") or []
    read = _expression_columns(draft.expr, [c["name"] for c in columns])
    if not read:
        return f"{draft.expr!r} reads no column of {draft.semantic_model}"
    tagged = {c["name"] for c in columns if c.get("pii")}
    keys = set(table.get("pk") or ())
    for column in read:
        if column not in tagged:
            continue
        counted_key = (
            draft.agg == "count_distinct"
            and column in keys
            and draft.expr.strip().strip('"') == column
        )
        if not counted_key:
            return (
                f"it reads {draft.semantic_model}.{column}, which is tagged PII; "
                "only the distinct count of a table's own key may read one"
            )
    unserved = [
        name
        for name in template_names([draft.filter or ""])
        if served is not None
        and name not in {g.name for g in served}
        and same_as(name, served) is None
    ]
    if unserved:
        # Before the check below, whose "query it with the question's
        # filters" would advise a filter no query can express.
        return (
            f"its filter reads {', '.join(unserved)}, which the semantic layer "
            "does not serve, so no metric or query can be filtered to it"
        )
    same = (computed or {}).get(
        computation(draft.semantic_model, draft.agg, draft.expr)
    )
    if same is not None:
        return f"the listed metric {same} {ALREADY}: {QUERY_IT}"
    return None


def layer_refusal(build: Build, name: str) -> str | None:
    """Why the layer refuses the draft ``name`` it validated as ``build``:
    any error, or an ``UNSUPPORTED`` warning on the draft, whose queries
    would be refused."""
    path = path_of(name)
    problems = [
        issue
        for issue in build.issues
        if issue.level == "ERROR"
        or (
            issue.rule == "UNSUPPORTED"
            and (issue.file == path or issue.element == f"metric:{name}")
        )
    ]
    if not problems:
        return None
    return "; ".join(str(issue) for issue in problems[:8])


def validate(project: Project, name: str, text: str, clock: Clock) -> Build:
    """The layer's verdict on ``text`` as the unsaved draft ``name``, tried
    again after a pause while the layer is busy. Raises what the client
    raises otherwise."""
    for attempt in range(BUSY_ATTEMPTS):
        try:
            return project.validate({path_of(name): text})
        except Exception as error:
            if status_of(error) != _BUSY or attempt == BUSY_ATTEMPTS - 1:
                raise
            clock.sleep(2.0 * 2**attempt)
    raise AssertionError("unreachable")


# ---------------------------------------------------------------------------
# Confirmation
# ---------------------------------------------------------------------------


class DraftNotFound(Exception):
    """No draft of that id is the caller's."""


class DraftChanged(Exception):
    """The confirmation names a hash that is not the draft's."""


class DraftBusy(Exception):
    """Another draft is being validated or confirmed."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("another drafted metric is being added; try again shortly")
        self.retry_after = retry_after


@dataclass
class Confirmed:
    """Where a confirmation left the draft, and the answer to its question
    when it is served."""

    draft: dict[str, Any]
    answer: dict[str, Any] | None = None
    #: Whether this call moved the draft to where it is.
    moved: bool = False


#: ``(project, request record) -> answer``: the question run on the served
#: build, as the chat answers it.
Answer = Callable[[Project, Mapping[str, Any]], dict[str, Any]]
#: ``(project, build) -> None``: make the graph mirror that build.
Mirror = Callable[[Project, int], None]


@dataclass
class Confirmer:
    """``open_project`` gives the system's semantic project as the app's
    login; ``answer`` runs the draft's question once it is served;
    ``mirror`` records the served build in the graph, best effort."""

    open_project: Callable[[], Project | None]
    answer: Answer
    mirror: Mirror | None = None
    clock: Clock = field(default_factory=Clock)
    wait_seconds: float = CONFIRM_WAIT_SECONDS

    def confirm(self, draft_id: str, definition_hash: str, asker: str) -> Confirmed:
        """Confirm the draft as the module says. Raises
        :class:`DraftNotFound`, :class:`DraftChanged`, :class:`DraftBusy`,
        and what the client and RonDB raise outside the steps it records."""
        from auto_ontology.dal.metric_drafts import get_draft
        from auto_ontology.store import lease
        from auto_ontology.store.errors import LeaseHeldError

        row = self._owned(get_draft(draft_id), asker, definition_hash)
        if row["state"] not in (s.METRIC_DRAFT_PENDING, s.METRIC_DRAFT_CONFIRMING):
            return self._as_it_ended(row)
        try:
            with lease.held(LEASE, wait_seconds=self.wait_seconds):
                row = self._owned(get_draft(draft_id), asker, definition_hash)
                if row["state"] not in (
                    s.METRIC_DRAFT_PENDING,
                    s.METRIC_DRAFT_CONFIRMING,
                ):
                    return self._as_it_ended(row)
                return self._confirm(row)
        except LeaseHeldError as busy:
            raise DraftBusy(busy.retry_after) from busy

    @staticmethod
    def _owned(
        row: dict[str, Any] | None, asker: str, definition_hash: str
    ) -> dict[str, Any]:
        if row is None or row["asker"] != asker:
            raise DraftNotFound()
        if row["definition_hash"] != definition_hash:
            raise DraftChanged()
        return row

    def _as_it_ended(self, row: dict[str, Any]) -> Confirmed:
        if row["state"] != s.METRIC_DRAFT_COMPLETED:
            return Confirmed(row)
        project = self.open_project()
        if project is None:
            return Confirmed(row)
        return Confirmed(row, self._answer(project, row))

    def _answer(
        self, project: Project, row: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        try:
            return self.answer(project, row["query"])
        except Exception as error:
            logger.warning("The drafted metric's question failed", exc_info=True)
            return {"error": f"the question did not run: {error}"}

    def _end(
        self,
        row: Mapping[str, Any],
        state: str,
        message: str | None = None,
        build_id: int | None = None,
    ) -> dict[str, Any]:
        from auto_ontology.dal.metric_drafts import get_draft, move_draft

        move_draft(
            row["id"],
            from_states=(s.METRIC_DRAFT_CONFIRMING,),
            state=state,
            message=message,
            build_id=build_id,
        )
        found = get_draft(row["id"])
        assert found is not None
        return found

    def _confirm(self, row: dict[str, Any]) -> Confirmed:
        from auto_ontology.dal.metric_drafts import move_draft

        move_draft(
            row["id"],
            from_states=(s.METRIC_DRAFT_PENDING, s.METRIC_DRAFT_CONFIRMING),
            state=s.METRIC_DRAFT_CONFIRMING,
        )
        project = self.open_project()
        if project is None:
            return Confirmed(
                self._end(
                    row, s.METRIC_DRAFT_FAILED, "the system has no semantic project"
                ),
                moved=True,
            )
        path = path_of(row["name"])
        stored = project.read_file(path)
        if stored is not None and stored.etag != row["definition_hash"]:
            return Confirmed(
                self._end(
                    row,
                    s.METRIC_DRAFT_FAILED,
                    f"{path} exists with another definition; ask again for a new draft",
                ),
                moved=True,
            )
        before = _newest(project)
        if stored is None:
            try:
                project.save_file(path, row["definition"], None)
            except FileChanged:
                return Confirmed(
                    self._end(
                        row,
                        s.METRIC_DRAFT_FAILED,
                        f"{path} was written by someone else while it was saved",
                    ),
                    moved=True,
                )
        build = _compiled(project, before, self.clock)
        if build is None or build.status != "VALID":
            message = _failure(build)
            message += _withdraw(
                project, path, row["definition_hash"], build, self.clock
            )
            return Confirmed(self._end(row, s.METRIC_DRAFT_FAILED, message), moved=True)
        if project.deployment_mode == "PINNED":
            return Confirmed(
                self._end(
                    row,
                    s.METRIC_DRAFT_PROMOTION,
                    f"build {build.id} holds the metric; a Data owner promotes it in "
                    "Hopsworks, since the semantic project is PINNED",
                    build.id,
                ),
                moved=True,
            )
        served = self._await_served(project, build, row["name"])
        if served is None:
            return Confirmed(
                self._end(
                    row,
                    s.METRIC_DRAFT_COMPLETED,
                    f"build {build.id} holds the metric but was not served after "
                    f"{SERVING_WAIT_SECONDS:.0f} s; ask the question again shortly",
                    build.id,
                ),
                moved=True,
            )
        ended = self._end(row, s.METRIC_DRAFT_COMPLETED, None, served)
        if self.mirror is not None:
            try:
                self.mirror(project, served)
            except Exception:
                # The app's watch mirrors the served build within a minute.
                logger.exception("Could not mirror build %s after a draft", served)
        return Confirmed(ended, self._answer(project, row), moved=True)

    def _await_served(self, project: Project, build: Build, name: str) -> int | None:
        """The build the gateway serves once it holds ``name`` and is no
        older than ``build``; ``None`` after :data:`SERVING_WAIT_SECONDS`."""
        started = self.clock.now()
        while True:
            try:
                served = project.serving_build()
                if (
                    served is not None
                    and build.id is not None
                    and served >= build.id
                    and name in {m.name for m in project.metrics()}
                ):
                    return served
            except Exception:
                logger.warning("Could not read the served build", exc_info=True)
            if self.clock.now() - started >= SERVING_WAIT_SECONDS:
                return None
            self.clock.sleep(POLL_SECONDS)


def _newest(project: Project) -> int | None:
    builds = [b.id for b in project.builds() if b.id is not None]
    return max(builds) if builds else None


def _compiled(project: Project, before: int | None, clock: Clock) -> Build | None:
    """The build a compile made, or, when its outcome is unknown, the newest
    build after ``before`` once final; ``None`` when none is in
    :data:`OUTCOME_WAIT_SECONDS`."""
    try:
        return project.compile()
    except Exception:
        logger.warning("The draft's compile has an unknown outcome", exc_info=True)
    started = clock.now()
    while clock.now() - started < OUTCOME_WAIT_SECONDS:
        try:
            newer = [
                b
                for b in project.builds()
                if b.id is not None and (before is None or b.id > before)
            ]
        except Exception:
            newer = []
        if newer:
            newest = max(newer, key=lambda b: b.id or 0)
            if newest.status in FINAL:
                return newest if newest.status == "VALID" else project.build(newest.id)
        clock.sleep(POLL_SECONDS)
    return None


def _failure(build: Build | None) -> str:
    if build is None:
        return f"no build appeared in {OUTCOME_WAIT_SECONDS:.0f} s"
    issues = "; ".join(str(issue) for issue in build.errors[:8]) or "no issue given"
    return f"build {build.id} is {build.status}: {issues}"


def _withdraw(
    project: Project, path: str, etag: str, build: Build | None, clock: Clock
) -> str:
    """Delete the draft's file when it still holds what was saved, and
    compile once more; what happened, for the message."""
    try:
        current = project.read_file(path)
        if current is None:
            return f"; {path} is gone"
        if current.etag != etag:
            return f"; {path} changed since it was saved and is left as it is"
        project.delete_file(path, etag)
    except FileChanged:
        return f"; {path} changed since it was saved and is left as it is"
    except Exception as error:
        logger.warning("Could not delete %s", path, exc_info=True)
        return f"; {path} could not be deleted: {error}"
    again = _compiled(project, build.id if build is not None else None, clock)
    status = f", build {again.id} is {again.status}" if again is not None else ""
    return f"; {path} was deleted again{status}"
