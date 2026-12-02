# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What the ontology and the Hopsworks semantic layer share: names, and
questions.

Names: what the semantic layer accepts as the name of a semantic model,
entity, dimension, measure, metric or saved query, ported from the semantic
layer CLI's scaffold (``hopsworks/cli/commands/semantic.py`` in
hopsworks-api: ``_snake``, ``_valid_name``, ``_element_name``, ``_column``,
``_claim``, ``_entity_name``), which follows the compiler's rules
(``hopsworks-semantic/.../validate/Validator.java``): lower case letters,
digits and underscores, starting with a letter, ending with a letter or a
digit, at least two characters, no ``__``, never a time grain,
``metric_time`` or ``mf_internal_uuid``, and for an entity, a dimension or a
measure never one of the SQL keywords of :data:`ELEMENT_KEYWORDS`.

Questions: a :class:`Suggestion` is a question the semantic layer answers,
carried by the semantic project as a saved query (:func:`saved_query`).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

GRAINS = frozenset(
    {
        "nanosecond",
        "microsecond",
        "millisecond",
        "second",
        "minute",
        "hour",
        "day",
        "week",
        "month",
        "quarter",
        "year",
    }
)
#: Names the compiler's NAMING rule refuses for any element.
RESERVED_NAMES = frozenset({"metric_time", "mf_internal_uuid"}) | GRAINS
#: Words the compiler's RESERVED_KEYWORD rule refuses as the name of an
#: entity, a dimension or a measure.
ELEMENT_KEYWORDS = frozenset(
    """
    and as create distinct for from full having in inner into is join left like natural not
    null on or right select union using where with
    """.split()  # noqa: SIM905 - one word per line would take 26 lines
)
#: The words the semantic layer's expression parser (Calcite 1.42) does not
#: read as a column name, such as ``value`` or ``date``: a column named so is
#: quoted in an ``expr``.
SQL_KEYWORDS = frozenset(
    """
    abs all allocate allow alter and any are array array_max_cardinality as asensitive
    asof asymmetric at atomic authorization avg begin begin_frame begin_partition
    between bigint binary bit blob boolean both by call called cardinality cascaded
    case cast ceil ceiling char char_length character character_length check classifier
    clob close coalesce collate collect column commit condition connect constraint
    contains convert corr corresponding count covar_pop covar_samp create cross cube
    cume_dist current current_row current_transform_group_for_type cursor cycle date
    datetime day deallocate dec decimal declare default define delete dense_rank deref
    describe deterministic disallow disconnect distinct double drop dynamic each
    element else empty end end_frame end_partition equals escape every except exec
    execute exists exp explain extend external extract false fetch filter first_value
    float floor for foreign frame_row free friday from full function fusion get global
    grant group grouping groups having hold hour identity import in indicator initial
    inner inout insensitive insert int integer intersect intersection interval into is
    join json_array json_arrayagg json_exists json_object json_objectagg json_query
    json_scope json_value lag language large last_value lateral lead leading left like
    like_regex limit ln local lower match match_condition match_number match_recognize
    matches max measure measures member merge method min minus minute mod modifies
    module monday month multiset national natural nchar nclob new next no none
    normalize not nth_value ntile null nullif numeric occurrences_regex octet_length of
    offset old omit on one only open or order ordinal out outer over overlaps overlay
    parameter partition pattern per percent percent_rank percentile_cont
    percentile_disc period permute portion position position_regex power precedes
    precision prepare prev primary procedure qualify range rank reads real recursive
    ref references referencing regr_avgx regr_avgy regr_count regr_intercept regr_r2
    regr_slope regr_sxx regr_sxy regr_syy release reset result return returns revoke
    right rollback rollup row row_number rows running safe_cast safe_offset
    safe_ordinal saturday savepoint scope scroll search second seek select sensitive
    set show similar skip smallint some specific specifictype sql sqlexception sqlstate
    sqlwarning sqrt start static stddev_pop stddev_samp stream submultiset subset
    substring substring_regex succeeds sum sunday symmetric system system_time table
    tablesample then thursday time timestamp timezone_hour timezone_minute tinyint to
    trailing translate translate_regex translation treat trigger trim trim_array true
    truncate try_cast tuesday uescape union unique unknown unnest unsigned update upper
    upsert using uuid value value_of values var_pop var_samp varbinary varchar variant
    varying versioning wednesday when whenever where width_bucket window with within
    without year
    """.split()  # noqa: SIM905 - one word per line would take 368 lines
)
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")


def snake(raw: str) -> str:
    """``raw`` in lower snake case, starting with a letter and ending with a
    letter or digit, with no ``__``."""
    name = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
    return name if name[:1].isalpha() else f"f_{name}".rstrip("_")


def valid_name(name: str) -> bool:
    """Whether a :func:`snake` name passes the compiler's NAMING and
    RESERVED_KEYWORD rules."""
    return len(name) > 1 and name not in RESERVED_NAMES and name not in ELEMENT_KEYWORDS


def element_name(raw: str) -> str:
    """``raw`` as a name the compiler accepts, suffixed ``_value`` when it is
    too short, reserved or an SQL keyword."""
    name = snake(raw)
    return name if valid_name(name) else f"{name}_value"


def column_expr(raw: str) -> str:
    """A feature as the text of an ``expr``: bare when it parses as a column
    name, else a quoted identifier."""
    if _IDENTIFIER.match(raw) and raw not in SQL_KEYWORDS:
        return raw
    return '"' + raw.replace('"', '""') + '"'


def claim(name: str, prefix: str, free: Callable[[str], bool]) -> str:
    """``name``, or ``<prefix>_<name>`` when it is not free, numbered when
    that is not free either."""
    candidate, n = name, 1
    while not free(candidate):
        candidate = f"{prefix}_{name}" if n == 1 else f"{prefix}_{name}_{n}"
        n += 1
    return candidate


def entity_name(column: str, model: str) -> str:
    """``customer`` for a key ``customer_id``, the model for ``id``; the
    whole column when the stem is not a valid name."""
    if column == "id":
        return model
    stem = snake(column[:-3]) if column.endswith("_id") else ""
    return stem if valid_name(stem) else element_name(column)


def _valid(name: str, used: Iterable[str]) -> str:
    """``name`` as the semantic layer accepts one, and not in ``used``."""
    made = re.sub(r"[^a-z0-9_]+", "_", name.lower())
    made = re.sub(r"_{2,}", "_", made).strip("_")
    if not made or not made[0].isalpha():
        made = f"n_{made}" if made else "n"
    if len(made) < 2 or made in RESERVED_NAMES | ELEMENT_KEYWORDS:
        made = f"{made}_value"
    taken = set(used)
    candidate, number = made, 2
    while candidate in taken:
        candidate = f"{made}_{number}"
        number += 1
    return candidate


def semantic_name(name: str, used: Iterable[str] = ()) -> str:
    """``name`` as the semantic layer accepts the name of a model, entity,
    dimension, metric or saved query, and not in ``used``."""
    return _valid(name, used)


@dataclass(frozen=True)
class Suggestion:
    """A question about the data, as the semantic layer answers it.

    ``group_by`` and ``order_by`` use the semantic layer's qualified names,
    such as ``customer__country`` and ``metric_time__month``; an ``order_by``
    that starts with ``-`` is descending. ``where`` holds conditions in the
    semantic layer's template form, such as
    ``{{ Dimension('order__status') }} = 'COMPLETED'``.
    """

    name: str
    question: str
    metrics: tuple[str, ...]
    group_by: tuple[str, ...] = ()
    where: tuple[str, ...] = ()
    order_by: tuple[str, ...] = ()
    limit: int | None = None
    #: Why the question is worth asking.
    why: str | None = None
    #: A person has confirmed it. Until then it is marked as generated.
    certified: bool = False


def _reference(name: str) -> str:
    """A qualified group-by name in the form a manifest refers to it by."""
    base, _, last = name.rpartition("__")
    if base and last in GRAINS:
        return f"TimeDimension('{base}', '{last}')"
    return f"Dimension('{name}')" if base else f"Entity('{name}')"


def saved_query(suggestion: Suggestion) -> dict[str, Any]:
    """``suggestion`` as a saved query of a manifest.

    A saved query is the only form in which the semantic layer keeps a
    question, and it has no state of its own, so one that no person has
    certified says so in its label and description.
    """
    order_by = []
    for name in suggestion.order_by:
        descending = name.startswith("-")
        name = name.lstrip("-")
        target = f"Metric('{name}')" if name in suggestion.metrics else _reference(name)
        order_by.append(f"{target}.descending(True)" if descending else target)
    parameters: dict[str, Any] = {
        "metrics": list(suggestion.metrics),
        "group_by": [_reference(name) for name in suggestion.group_by],
    }
    if suggestion.where:
        parameters["where"] = {
            "where_filters": [
                {"where_sql_template": condition} for condition in suggestion.where
            ]
        }
    if order_by:
        parameters["order_by"] = order_by
    if suggestion.limit is not None:
        parameters["limit"] = suggestion.limit
    status = (
        "Certified in the ontology."
        if suggestion.certified
        else "Generated by the ontology, not yet certified."
    )
    label = suggestion.question.strip()
    if not suggestion.certified:
        label = f"{label[:243]} (suggested)"
    return {
        "name": suggestion.name,
        "label": label[:255],
        "description": " ".join(filter(None, (status, suggestion.why)))[:1000],
        "query_params": parameters,
        "exports": [],
    }


@dataclass(frozen=True)
class Asked:
    """A question members have put to the semantic layer, by its shape."""

    suggestion: Suggestion
    #: Executions that succeeded with rows.
    times: int
    #: Members who ran it.
    users: int


def _qualified(reference: Any) -> str | None:
    """A group-by of a recorded request as a qualified name."""
    if isinstance(reference, str):
        return reference
    if not isinstance(reference, Mapping) or not reference.get("name"):
        return None
    if reference.get("grain"):
        return f"{reference['name']}__{reference['grain']}"
    part = reference.get("datePart", reference.get("date_part"))
    return f"{reference['name']}__extract_{part}" if part else str(reference["name"])


def _words(name: str) -> str:
    base, _, last = name.rpartition("__")
    if base and last in GRAINS:
        return f"per {last}"
    return last.replace("_", " ")


def asked(history: Iterable[Mapping[str, Any]]) -> list[Asked]:
    """The questions in a semantic project's query history, most asked first.

    ``history`` are the rows of the client's ``SemanticProject.query_history``
    as mappings. A question is the metrics and the grouping of a query that
    succeeded and returned rows; two queries that differ only in their
    conditions, order or limit are one question, counted by executions and by
    members. Conditions are left out on purpose: they hold the values a member
    filtered on, which are nobody else's to read and no part of a question
    worth offering to everyone. A run of a saved query is not counted: it is a
    question the project already has.
    """
    found: dict[tuple[tuple[str, ...], tuple[str, ...]], tuple[int, set[str]]] = {}
    for row in history:
        request = row.get("request")
        if isinstance(request, str):
            try:
                request = json.loads(request)
            except ValueError:
                continue
        if not isinstance(request, Mapping) or request.get("savedQuery"):
            continue
        if str(row.get("status", "")).upper() != "SUCCEEDED" or not row.get("rows"):
            continue
        metrics = tuple(sorted(str(metric) for metric in request.get("metrics") or []))
        if not metrics:
            continue
        references = [_qualified(found) for found in request.get("groupBy") or []]
        group_by = tuple(sorted(name for name in references if name))
        times, users = found.get((metrics, group_by), (0, set()))
        found[(metrics, group_by)] = (times + 1, users | {str(row.get("user"))})
    questions = []
    for (metrics, group_by), (times, users) in found.items():
        shape = "|".join((*metrics, "", *group_by))
        digest = hashlib.sha256(shape.encode()).hexdigest()[:8]
        dimensions = [
            _words(name) for name in group_by if not _words(name).startswith("per ")
        ]
        grains = [_words(name) for name in group_by if _words(name).startswith("per ")]
        question = " and ".join(_words(metric) for metric in metrics)
        if dimensions:
            question += f" by {', '.join(dimensions)}"
        if grains:
            question += f", {' '.join(grains)}"
        questions.append(
            Asked(
                Suggestion(
                    name=f"asked_{_valid(metrics[0], ())[:40]}_{digest}",
                    question=question[:1].upper() + question[1:],
                    metrics=metrics,
                    group_by=group_by,
                    why=f"Asked {times} times by {len(users)} members.",
                ),
                times,
                len(users),
            )
        )
    return sorted(questions, key=lambda q: (-q.users, -q.times, q.suggestion.name))


def unanswerable(project: Any, suggestion: Suggestion) -> str | None:
    """Why the semantic project ``project`` of the ``hopsworks`` client cannot
    answer ``suggestion``, or ``None`` when it answers with rows.

    The question is run as the caller, on the project's current build and
    with at most ten rows asked for, so it need not be a saved query yet. A
    suggestion is worth keeping only if this returns ``None``.
    """
    try:
        rows = project.query(
            metrics=list(suggestion.metrics),
            group_by=list(suggestion.group_by) or None,
            where=list(suggestion.where) or None,
            order_by=list(suggestion.order_by) or None,
            limit=min(suggestion.limit or 10, 10),
            dataframe_type="python",
        )
    except Exception as exc:
        return f"the semantic layer refused it: {exc}"
    return None if rows else "it returns no rows"


def project_name(slug: str) -> str:
    """The semantic project of the ontology system ``slug``: its name as the
    semantic layer accepts one."""
    return _valid(slug, ())
