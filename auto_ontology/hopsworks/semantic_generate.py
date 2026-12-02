# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The system's semantic project, generated from the ontology (plan D40).

:func:`generate` makes the one file compile owns, ``models/generated.yml``
in the dbt format, from a :class:`Schema`: the feature groups the graph
holds, their features with types, the Terms and column attributes that name
and describe them, their keys, the semantic foreign keys marked for join
paths, and which columns are tagged PII.

  semantic model    one per feature group, ``model: ref('<feature group>')``
                    with its feature group and version pinned in
                    ``config.meta.hopsworks``; label and description from
                    its Term
  primary entity    the feature group's single-column key, named once per key
                    (:func:`~auto_ontology.hopsworks.semantic_bridge.entity_name`);
                    a model-level ``primary_entity`` when there is no such
                    key, as Hopsworks' scaffold does
  foreign entity    a semantic foreign key used in join paths, named as the
                    key it points at, so that the two models join
  dimension         every other column, named after its column attribute:
                    ``time`` at day grain over a date or a timestamp,
                    ``categorical`` otherwise, numeric columns included; none
                    over ``json`` or a composite type (spike S5)
  measure, metric   a distinct count of the key, and what the strong model
                    proposes for the table (:class:`TableProposal`), each
                    with a simple metric; never a sum or an average over
                    anything but numbers
  agg time          the feature group's event time, else the model's choice
                    among the table's own dates, else a parent's date through
                    one to-one entity (``order__order_date``), else none
  ratio, derived    a few across the system, proposed by the strong model
  saved queries     the suggested questions, given by the caller

A column tagged PII is never a dimension, a time path or part of a
measure (plan D46), and a feature group whose event time is tagged PII gets
no semantic model, since the compiler adds a time dimension for an event
time by itself (``hopsworks-semantic/.../build/EventTime.java``). A key
tagged PII, the feature group's primary key or the column of a semantic
foreign key, still serves joins: it stays an entity, and a primary key keeps
its distinct count, the one measure that reads it. A column Trino reads
under another name than its feature's is not read at all: the semantic
layer addresses a column by its feature's name (plan D36).

What a stored ``generated.yml`` defined is kept when it still holds
(:class:`Previous`), so that a metric keeps its name and definition from one
publication to the next and the model is asked only about tables it has not
seen. Names follow the layer's rules across the whole project: the names the
other files under ``models/`` use are never taken (:class:`Reserved`).

What the layer refuses at validation is dropped by its element
(:meth:`Generated.drop`), with what depends on it.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, TypeVar

import sqlglot
import sqlglot.expressions as exp
import yaml
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from auto_ontology.hopsworks.semantic_bridge import (
    claim,
    column_expr,
    element_name,
    entity_name,
)
from auto_ontology.utils.llm_invoke import StrictLLMOutputModel

logger = logging.getLogger(__name__)

#: The file compile owns, relative to the semantic project's root.
GENERATED = "models/generated.yml"
#: The most a definition file may hold (``SemanticSources.java``).
MAX_FILE_BYTES = 1_048_576

#: The key of the model's ``config.meta`` block where the generator records
#: its choices: whether the model was asked for measures, and the time its
#: measures aggregate by and why (plan Q23). The compiler ignores it.
NOTES = "ontology"

TIME = "time"
CATEGORICAL = "categorical"
PRIMARY = "primary"
FOREIGN = "foreign"
_ENTITY = "entity"
_MEASURE = "measure"

#: The aggregations a generated measure may use. ``percentile`` and
#: ``median`` do not plan on Trino (``Aggregation.java``).
AGGREGATIONS = ("sum", "count", "count_distinct", "average", "min", "max")
_NUMERIC_AGGREGATIONS = frozenset({"sum", "average"})
_ORDERED_AGGREGATIONS = frozenset({"min", "max"})

#: Measures the model is asked for per table, and ratio and derived metrics
#: per system.
MAX_TABLE_MEASURES = 5
MAX_CROSS_METRICS = 5
#: Tables asked about at once.
ASK_WORKERS = 4

_NUMERIC = frozenset(
    {
        "tinyint",
        "smallint",
        "int",
        "integer",
        "bigint",
        "long",
        "float",
        "double",
        "real",
        "decimal",
        "numeric",
    }
)
_TIME_TYPES = frozenset({"date", "timestamp", "datetime"})
#: Types no dimension reads: the gateway answers HTTP 500 for a ``json``
#: column, which builds VALID (spike S5), and the compiler types the
#: composite ones ``ANY``.
_UNREADABLE = frozenset({"json", "array", "map", "row", "struct"})
_SAMPLES = 3
_SAMPLE_CHARS = 40

#: An issue's ``element``: what it names in the definitions.
_ELEMENT = re.compile(
    r"(?:semantic_model:(?P<model>[^.]+)"
    r"(?:\.(?P<kind>entity|measure|dimension):(?P<part>.+))?"
    r"|metric:(?P<metric>.+)|saved_query:(?P<saved>.+))\Z"
)


def base_type(data_type: str | None) -> str:
    """The type name without its parameters: ``timestamp`` of
    ``timestamp(0) with time zone``, ``decimal`` of ``decimal(10,2)``."""
    return re.split(r"[(<\s]", (data_type or "").strip().lower(), maxsplit=1)[0]


def dimension_type(data_type: str | None) -> str | None:
    """``time`` for a date or a timestamp, ``categorical`` for any other
    column a dimension may read, ``None`` for one it may not. A ``time``
    column is categorical: the compiler refuses a time dimension over it."""
    base = base_type(data_type)
    if base in _UNREADABLE:
        return None
    return TIME if base in _TIME_TYPES else CATEGORICAL


def is_numeric(data_type: str | None) -> bool:
    return base_type(data_type) in _NUMERIC


# ---------------------------------------------------------------------------
# What the generator reads
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceColumn:
    """A feature of a feature group, as the ontology knows it."""

    name: str
    data_type: str | None
    #: The name of its column attribute, the ontology's word for it.
    label: str | None = None
    description: str | None = None
    pii: bool = False
    #: The column Trino reads through a data source's catalog, when it is not
    #: the feature's name.
    source_column: str | None = None
    samples: tuple[str, ...] = ()

    @property
    def addressable(self) -> bool:
        """Whether the semantic layer can read it: by its feature's name,
        which is the source's column name, whatever the case."""
        return not self.source_column or self.source_column.lower() == self.name.lower()


@dataclass(frozen=True)
class SourceTable:
    """A feature group of the system."""

    name: str
    version: int
    columns: tuple[SourceColumn, ...]
    primary_key: tuple[str, ...] = ()
    event_time: str | None = None
    #: Only for a feature group of another feature store than the project's.
    feature_store: str | None = None
    term: str | None = None
    description: str | None = None

    def column(self, name: str) -> SourceColumn | None:
        lowered = name.lower()
        return next((c for c in self.columns if c.name.lower() == lowered), None)


@dataclass(frozen=True)
class Join:
    """A semantic foreign key used in join paths: ``table.column`` points at
    ``target.target_column``, tables by feature group name."""

    table: str
    column: str
    target: str
    target_column: str


@dataclass(frozen=True)
class Schema:
    tables: tuple[SourceTable, ...]
    joins: tuple[Join, ...] = ()


@dataclass
class Reserved:
    """The names the other files of the semantic project use, which the
    generated file never takes."""

    #: Semantic models, entities, dimensions and measures.
    elements: set[str] = field(default_factory=set)
    metrics: set[str] = field(default_factory=set)
    saved_queries: set[str] = field(default_factory=set)
    #: Labels of metrics and of semantic models, unique in a project.
    labels: set[str] = field(default_factory=set)


def _items(document: Any, key: str) -> list[Mapping[str, Any]]:
    found = document.get(key) if isinstance(document, Mapping) else None
    return [item for item in found or () if isinstance(item, Mapping)]


def reserved(files: Mapping[str, str]) -> Reserved:
    """The names ``files`` (path to text) define. A file that does not parse
    reserves nothing: validation reports it."""
    names = Reserved()
    for text in files.values():
        try:
            document = yaml.safe_load(text)
        except yaml.YAMLError:
            continue
        for model in _items(document, "semantic_models"):
            names.elements.add(str(model.get("name")))
            if model.get("label"):
                names.labels.add(str(model["label"]))
            if model.get("primary_entity"):
                names.elements.add(str(model["primary_entity"]))
            for kind in ("entities", "dimensions", "measures"):
                names.elements.update(str(e.get("name")) for e in _items(model, kind))
        for metric in _items(document, "metrics"):
            names.metrics.add(str(metric.get("name")))
            if metric.get("label"):
                names.labels.add(str(metric["label"]))
        for query in _items(document, "saved_queries"):
            names.saved_queries.add(str(query.get("name")))
    return names


@dataclass(frozen=True)
class Previous:
    """What a stored ``generated.yml`` defined: each semantic model by the
    feature group it reads, and the metrics."""

    models: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    metrics: tuple[Mapping[str, Any], ...] = ()

    @classmethod
    def parse(cls, text: str | None) -> Previous:
        """``text`` as :meth:`Generated.render` wrote it; nothing for a file
        that is absent or does not parse."""
        try:
            document = yaml.safe_load(text) if text else None
        except yaml.YAMLError:
            return cls()
        models = {}
        for model in _items(document, "semantic_models"):
            meta = ((model.get("config") or {}).get("meta") or {}).get("hopsworks")
            if isinstance(meta, Mapping) and meta.get("feature_group"):
                models[str(meta["feature_group"])] = model
        return cls(models, tuple(_items(document, "metrics")))


# ---------------------------------------------------------------------------
# What the generator writes
# ---------------------------------------------------------------------------


@dataclass
class Entity:
    name: str
    type: str
    column: str


@dataclass
class Dimension:
    name: str
    type: str
    column: str
    label: str | None = None
    description: str | None = None


@dataclass
class Measure:
    name: str
    agg: str
    expr: str
    #: The features it reads.
    columns: tuple[str, ...]
    label: str | None = None
    description: str | None = None
    #: A parent's time dimension through a to-one entity
    #: (``<entity>__<dimension>``), or ``None`` for the model's own or none.
    agg_time: str | None = None


@dataclass
class Model:
    name: str
    table: SourceTable
    label: str | None = None
    description: str | None = None
    entities: list[Entity] = field(default_factory=list)
    dimensions: list[Dimension] = field(default_factory=list)
    measures: list[Measure] = field(default_factory=list)
    #: The model-level ``primary_entity`` of a table without a usable key.
    primary_entity: str | None = None
    #: ``defaults.agg_time_dimension``: one of its own time dimensions.
    agg_time: str | None = None
    #: The generator's choices, under ``config.meta.ontology`` (:data:`NOTES`).
    notes: dict[str, Any] = field(default_factory=dict)

    @property
    def primary(self) -> str | None:
        """The entity its dimensions are qualified by."""
        found = next((e for e in self.entities if e.type == PRIMARY), None)
        return found.name if found is not None else self.primary_entity

    @property
    def joinable(self) -> str | None:
        """The entity other models join it by: a primary one with a column."""
        found = next((e for e in self.entities if e.type == PRIMARY), None)
        return found.name if found is not None else None

    def time_dimensions(self) -> list[Dimension]:
        return [d for d in self.dimensions if d.type == TIME]


@dataclass
class Metric:
    name: str
    type: str
    label: str | None = None
    description: str | None = None
    measure: str | None = None
    numerator: str | None = None
    denominator: str | None = None
    expr: str | None = None
    #: The metrics a ratio or derived metric reads.
    inputs: tuple[str, ...] = ()


def _clean(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if value not in (None, [])}


@dataclass
class Generated:
    """The generated file's definitions, and one report line for each thing
    left out or chosen on the way."""

    models: list[Model] = field(default_factory=list)
    metrics: list[Metric] = field(default_factory=list)
    saved_queries: list[dict[str, Any]] = field(default_factory=list)
    report: list[str] = field(default_factory=list)
    #: The YAML comment the file opens with.
    header: str = ""

    def model(self, name: str) -> Model | None:
        return next((m for m in self.models if m.name == name), None)

    def model_of_measure(self, measure: str) -> Model | None:
        return next(
            (m for m in self.models if any(x.name == measure for x in m.measures)),
            None,
        )

    def metric_names(self) -> list[str]:
        return [metric.name for metric in self.metrics]

    def render(self) -> str:
        """The file's text."""
        document: dict[str, Any] = {"version": 2}
        if self.models:
            document["semantic_models"] = [_render_model(m) for m in self.models]
        if self.metrics:
            document["metrics"] = [_render_metric(m) for m in self.metrics]
        if self.saved_queries:
            document["saved_queries"] = sorted(
                self.saved_queries, key=lambda query: str(query["name"])
            )
        body = yaml.safe_dump(document, sort_keys=False, allow_unicode=True, width=1000)
        return f"{self.header}{body}"

    def drop(self, element: str, why: str) -> bool:
        """Leave out what the layer's ``element`` names
        (``semantic_model:<m>[.entity|.measure|.dimension:<x>]``,
        ``metric:<m>``, ``saved_query:<q>``) and what reads it, with a report
        line each; whether it named anything generated."""
        found = _ELEMENT.match(element or "")
        if found is None:
            return False
        if found["saved"] is not None:
            return self._drop_saved_queries({found["saved"]}, why)
        if found["metric"] is not None:
            return self.drop_metrics({found["metric"]}, why)
        model = self.model(found["model"])
        if model is None:
            return False
        kind, part = found["kind"], found["part"]
        if kind is None:
            self._drop_model(model, why)
            return True
        if kind == "measure":
            return self._drop_measure(model, part, why)
        if kind == "dimension":
            return self._drop_dimension(model, part, why)
        return self._drop_entity(model, part, why)

    def drop_metrics(self, names: set[str], why: str) -> bool:
        """Leave out the metrics ``names`` and every metric and saved query
        that reads one."""
        dropped = dict.fromkeys(names & set(self.metric_names()), why)
        if not dropped:
            return False
        changed = True
        while changed:
            changed = False
            for metric in self.metrics:
                read = set(metric.inputs) & set(dropped)
                if metric.name not in dropped and read:
                    dropped[metric.name] = f"it reads {', '.join(sorted(read))}"
                    changed = True
        for name, reason in dropped.items():
            self.report.append(f"metric {name} left out: {reason}")
        self.metrics = [m for m in self.metrics if m.name not in dropped]
        self._drop_saved_queries(
            {
                str(query["name"])
                for query in self.saved_queries
                if set(_query_metrics(query)) & set(dropped)
            },
            "a metric it asks for is left out",
        )
        return True

    def _drop_saved_queries(self, names: set[str], why: str) -> bool:
        kept = [q for q in self.saved_queries if str(q["name"]) not in names]
        for name in sorted(names & {str(q["name"]) for q in self.saved_queries}):
            self.report.append(f"saved query {name} left out: {why}")
        changed = len(kept) != len(self.saved_queries)
        self.saved_queries = kept
        return changed

    def _drop_model(self, model: Model, why: str) -> None:
        self.report.append(f"semantic model {model.name} left out: {why}")
        self.models.remove(model)
        self.drop_metrics(
            {m.name for m in self.metrics if m.measure in _names(model.measures)},
            f"semantic model {model.name} is left out",
        )
        if model.joinable is not None:
            self._unjoin(model.joinable, f"semantic model {model.name} is left out")

    def _drop_measure(self, model: Model, name: str, why: str) -> bool:
        if name not in _names(model.measures):
            return False
        self.report.append(f"measure {model.name}.{name} left out: {why}")
        model.measures = [m for m in model.measures if m.name != name]
        self.drop_metrics(
            {m.name for m in self.metrics if m.measure == name},
            f"its measure {name} is left out",
        )
        return True

    def _drop_dimension(self, model: Model, name: str, why: str) -> bool:
        if name not in _names(model.dimensions):
            return False
        self.report.append(f"dimension {model.name}.{name} left out: {why}")
        model.dimensions = [d for d in model.dimensions if d.name != name]
        if model.agg_time == name:
            remaining = model.time_dimensions()
            model.agg_time = remaining[0].name if remaining else None
        if model.joinable is not None:
            self._untime(f"{model.joinable}__{name}")
        pattern = re.compile(rf"__{re.escape(name)}(?![a-z0-9_])")
        self._drop_saved_queries(
            {
                str(query["name"])
                for query in self.saved_queries
                if pattern.search(str(query.get("query_params")))
            },
            f"its dimension {model.name}.{name} is left out",
        )
        return True

    def _drop_entity(self, model: Model, name: str, why: str) -> bool:
        entity = next((e for e in model.entities if e.name == name), None)
        if entity is None:
            return False
        self.report.append(f"entity {model.name}.{name} left out: {why}")
        model.entities.remove(entity)
        if entity.type == PRIMARY:
            model.primary_entity = name
            self._unjoin(name, f"the entity {name} of {model.name} is left out")
        else:
            self._untime(f"{name}__", prefix=True, within=model)
        return True

    def _unjoin(self, entity: str, why: str) -> None:
        """Remove the foreign entities ``entity`` names, and the times the
        measures took through them."""
        for model in self.models:
            joined = [
                e for e in model.entities if e.name == entity and e.type == FOREIGN
            ]
            for found in joined:
                model.entities.remove(found)
                self.report.append(f"entity {model.name}.{entity} left out: {why}")
        self._untime(f"{entity}__", prefix=True)

    def _untime(
        self, path: str, *, prefix: bool = False, within: Model | None = None
    ) -> None:
        for model in [within] if within is not None else self.models:
            for measure in model.measures:
                time = measure.agg_time or ""
                if time == path or (prefix and time.startswith(path)):
                    measure.agg_time = None
                    self.report.append(
                        f"measure {model.name}.{measure.name} has no time: {time} "
                        "is left out"
                    )


def _names(items: Iterable[Any]) -> set[str]:
    return {item.name for item in items}


def _query_metrics(query: Mapping[str, Any]) -> list[str]:
    return [str(m) for m in (query.get("query_params") or {}).get("metrics") or ()]


def _render_model(model: Model) -> dict[str, Any]:
    hopsworks: dict[str, Any] = {
        "feature_group": model.table.name,
        "version": model.table.version,
    }
    if model.table.feature_store:
        hopsworks["feature_store"] = model.table.feature_store
    meta: dict[str, Any] = {"hopsworks": hopsworks}
    if model.notes:
        meta[NOTES] = model.notes
    return _clean(
        {
            "name": model.name,
            "label": model.label,
            "description": model.description,
            "model": f"ref('{model.table.name}')",
            "config": {"meta": meta},
            "defaults": {"agg_time_dimension": model.agg_time}
            if model.agg_time
            else None,
            "primary_entity": model.primary_entity,
            "entities": [
                _clean(
                    {"name": e.name, "type": e.type, "expr": _expr(e.name, e.column)}
                )
                for e in model.entities
            ],
            "dimensions": [_render_dimension(d) for d in model.dimensions],
            "measures": [
                _clean(
                    {
                        "name": m.name,
                        "label": m.label,
                        "description": m.description,
                        "agg": m.agg,
                        "expr": m.expr,
                        "agg_time_dimension": m.agg_time,
                    }
                )
                for m in model.measures
            ],
        }
    )


def _expr(name: str, column: str) -> str | None:
    """The ``expr`` of an element over ``column``; none when its name is the
    column."""
    expr = column_expr(column)
    return None if name == column == expr else expr


def _render_dimension(dimension: Dimension) -> dict[str, Any]:
    return _clean(
        {
            "name": dimension.name,
            "label": dimension.label,
            "description": dimension.description,
            "type": dimension.type,
            "expr": _expr(dimension.name, dimension.column),
            "type_params": {"time_granularity": "day"}
            if dimension.type == TIME
            else None,
        }
    )


def _render_metric(metric: Metric) -> dict[str, Any]:
    if metric.type == "simple":
        params: dict[str, Any] = {"measure": metric.measure}
    elif metric.type == "ratio":
        params = {"numerator": metric.numerator, "denominator": metric.denominator}
    else:
        params = {
            "expr": metric.expr,
            "metrics": [{"name": name} for name in metric.inputs],
        }
    return _clean(
        {
            "name": metric.name,
            "label": metric.label,
            "description": metric.description,
            "type": metric.type,
            "type_params": params,
        }
    )


# ---------------------------------------------------------------------------
# What the strong model is asked
# ---------------------------------------------------------------------------


class ProposedMeasure(StrictLLMOutputModel):
    name: str
    label: str
    description: str
    agg: str
    expr: str


class TableProposal(StrictLLMOutputModel):
    """The model's measures for one table, and the time they aggregate by."""

    measures: list[ProposedMeasure]
    time: str | None
    time_reason: str | None


class ProposedMetric(StrictLLMOutputModel):
    name: str
    label: str
    description: str
    kind: str
    numerator: str | None
    denominator: str | None
    expr: str | None
    metrics: list[str]


class MetricProposals(StrictLLMOutputModel):
    metrics: list[ProposedMetric]


T = TypeVar("T", bound=BaseModel)
#: ``(messages, schema) -> reply or None``, as
#: :func:`~auto_ontology.utils.llm_invoke.invoke_with_structured_output` with
#: a client bound.
Ask = Callable[[list[BaseMessage], type[T]], T | None]

_TABLE_SYSTEM = f"""\
You define the measures of one table for a semantic layer: aggregations a \
business user would ask for, each over this table's own columns.

Rules:
- agg is one of {", ".join(AGGREGATIONS)}.
- expr is a SQL expression over the listed columns only, such as \
quantity * unit_price: no sub-queries, no aggregate functions (agg is applied \
to expr), no other table.
- sum and average only over numeric columns, never over a key, an \
identifier, a code, a boolean, a date or a time.
- The number of distinct keys is already defined: do not repeat it.
- Prefer amounts, prices, quantities, durations and their products.
- name is a short snake_case identifier, label a short title, description one \
sentence saying what is measured.
- When time choices are listed, time is the one every measure of this table \
aggregates by, and time_reason says why in one sentence; otherwise both are null.
- At most {MAX_TABLE_MEASURES} measures; none when the table holds nothing to \
add up."""

_METRICS_SYSTEM = f"""\
You define a few metrics across existing metrics of a semantic layer: ratios \
(a numerator metric over a denominator metric, such as revenue per order) and \
derived metrics (an arithmetic expression over metrics, such as revenue minus \
cost).

Rules:
- Use only the metric names listed.
- kind is ratio or derived. A ratio names numerator and denominator and leaves \
expr null; a derived metric gives expr over the names in metrics and leaves \
numerator and denominator null.
- expr uses + - * / and parentheses only.
- name is a short snake_case identifier that is not one of the listed names, \
label a short title, description one sentence.
- At most {MAX_CROSS_METRICS}, only ones a business user would ask for; none \
is fine."""


def _clip(text: Any, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def table_prompt(
    table: SourceTable, columns: Sequence[SourceColumn], times: Sequence[str]
) -> list[BaseMessage]:
    """The messages that ask for ``table``'s measures, showing only
    ``columns`` (never one tagged PII) and the ``times`` it may aggregate
    by."""
    lines = [f"Table: {table.name}"]
    if table.term:
        lines.append(f"Business term: {table.term}")
    if table.description:
        lines.append(f"Description: {_clip(table.description, 500)}")
    if table.primary_key:
        lines.append(f"Key: {', '.join(table.primary_key)}")
    lines += ["", "Columns:"]
    for column in columns:
        line = f"- {column.name} ({column.data_type or '?'})"
        if column.label:
            line += f" {column.label}"
        if column.description:
            line += f": {_clip(column.description, 200)}"
        if column.samples:
            shown = ", ".join(
                repr(_clip(value, _SAMPLE_CHARS)) for value in column.samples[:_SAMPLES]
            )
            line += f" e.g. {shown}"
        lines.append(line)
    if len(times) > 1:
        lines += ["", "Time choices:", *(f"- {time}" for time in times)]
    return [
        SystemMessage(content=_TABLE_SYSTEM),
        HumanMessage(content="\n".join(lines)),
    ]


def metrics_prompt(metrics: Sequence[tuple[Metric, Model]]) -> list[BaseMessage]:
    lines = ["Metrics:"]
    for metric, model in metrics:
        line = f"- {metric.name} on {model.label or model.name}"
        if metric.label:
            line += f": {metric.label}"
        if metric.description:
            line += f". {_clip(metric.description, 200)}"
        lines.append(line)
    return [
        SystemMessage(content=_METRICS_SYSTEM),
        HumanMessage(content="\n".join(lines)),
    ]


def default_ask(messages: list[BaseMessage], schema: type[T]) -> T | None:
    """The strong model (``REASONING``) the system is configured with."""
    from auto_ontology.utils.llm_invoke import (
        get_llm_client,
        invoke_with_structured_output,
    )

    return invoke_with_structured_output(get_llm_client(), messages, schema)


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------

_REFUSED = (
    exp.Select,
    exp.Subquery,
    exp.AggFunc,
    exp.Window,
    exp.Star,
    exp.Placeholder,
)
_ARITHMETIC = (
    exp.Column,
    exp.Identifier,
    exp.Literal,
    exp.Add,
    exp.Sub,
    exp.Mul,
    exp.Div,
    exp.Paren,
    exp.Neg,
)


def _parse(text: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(text, read="trino")
    except (sqlglot.errors.SqlglotError, ValueError):
        return None


def measure_expression(
    text: str,
    agg: str,
    table: SourceTable,
    keys: Iterable[str] = (),
    *,
    counted_key: str | None = None,
) -> tuple[str, tuple[str, ...]] | str:
    """``text`` as the ``expr`` of a measure of ``table`` with ``agg``, and
    the features it reads; or why it may not be one. ``keys`` are the
    columns of its entities, which a sum or an average never reads.
    ``counted_key`` is the primary entity's column, whose distinct count
    reads it even when it is tagged PII."""
    if agg not in AGGREGATIONS:
        return f"no aggregation {agg!r}"
    keys = {key.lower() for key in keys}
    tree = _parse(text)
    if tree is None:
        return f"{text!r} does not parse"
    if tree.find(*_REFUSED) is not None:
        return f"{text!r} is not a row-level expression"
    columns: list[str] = []
    for found in tree.find_all(exp.Column):
        if found.table and found.table.lower() != table.name.lower():
            return f"{text!r} reads another table"
        column = table.column(found.name)
        if column is None:
            return f"{text!r} reads {found.name}, which {table.name} does not have"
        counted = (
            agg == "count_distinct"
            and isinstance(tree, exp.Column)
            and column.name == counted_key
        )
        if column.pii and not counted:
            return f"{text!r} reads {column.name}, which is tagged PII"
        if not column.addressable:
            return (
                f"{text!r} reads {column.name}, which the semantic layer cannot "
                "address by its feature's name"
            )
        if dimension_type(column.data_type) is None:
            return f"{text!r} reads {column.name}, of type {column.data_type}"
        if agg in _NUMERIC_AGGREGATIONS and not is_numeric(column.data_type):
            return f"a {agg} over {column.name}, of type {column.data_type}"
        if agg in _NUMERIC_AGGREGATIONS and column.name.lower() in keys:
            return f"a {agg} over the key {column.name}"
        if (
            agg in _ORDERED_AGGREGATIONS
            and not is_numeric(column.data_type)
            and dimension_type(column.data_type) != TIME
        ):
            return f"a {agg} over {column.name}, of type {column.data_type}"
        found.set("table", None)
        found.set(
            "this",
            exp.to_identifier(
                column.name, quoted=column_expr(column.name) != column.name
            ),
        )
        if column.name not in columns:
            columns.append(column.name)
    if not columns and agg != "sum":
        return f"a {agg} of {text!r} reads no column"
    if isinstance(tree, exp.Column):
        return column_expr(columns[0]), tuple(columns)
    return tree.sql(dialect="trino"), tuple(columns)


def derived_expression(text: str, inputs: Sequence[str]) -> str | None:
    """``text`` when it is arithmetic over ``inputs`` and reads each, else
    ``None``."""
    tree = _parse(text)
    if tree is None or any(not isinstance(n, _ARITHMETIC) for n in tree.walk()):
        return None
    read = {column.name for column in tree.find_all(exp.Column)}
    return tree.sql(dialect="trino") if read == set(inputs) else None


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


class _Names:
    """Every name the generated file takes, by the scaffold's rules: a name
    is one kind of element across models (``ELEMENT_CONSISTENCY``), a measure
    name is used once (``UNIQUE_NAMES``), and two models with one primary
    entity share no dimension name (``PRIMARY_ENTITY_DIMENSION``)."""

    def __init__(self, taken: Reserved) -> None:
        self.reserved = taken
        self.kinds: dict[str, str] = {}
        self.pairs: set[tuple[str, str]] = set()
        self.models: set[str] = set()
        self.metrics: set[str] = set()
        self.labels: set[str] = set()
        self.taken: dict[str, set[str]] = {}

    def model(self, table: SourceTable) -> str:
        name = element_name(table.name)

        def free(candidate: str) -> bool:
            return (
                candidate not in self.models
                and candidate not in self.reserved.elements
                and candidate not in self.kinds
            )

        made = name if free(name) else claim(f"{name}_v{table.version}", name, free)
        self.models.add(made)
        self.taken[made] = set()
        return made

    def element(self, model: str, primary: str | None, name: str, kind: str) -> str:
        taken = self.taken[model]

        def free(candidate: str) -> bool:
            other = self.kinds.get(candidate)
            return (
                candidate not in taken
                and candidate not in self.reserved.elements
                and (other is None or (other == kind and kind != _MEASURE))
                and (
                    kind not in (TIME, CATEGORICAL)
                    or (primary, candidate) not in self.pairs
                )
            )

        claimed = claim(name, model, free)
        taken.add(claimed)
        self.kinds[claimed] = kind
        if kind in (TIME, CATEGORICAL):
            self.pairs.add((primary, claimed))
        return claimed

    def primary(self, model: str, name: str) -> str:
        """A primary entity's name, which no other model's key has."""

        def free(candidate: str) -> bool:
            return (
                candidate not in self.kinds and candidate not in self.reserved.elements
            )

        claimed = claim(name, model, free)
        self.kinds[claimed] = _ENTITY
        self.taken[model].add(claimed)
        return claimed

    def metric(self, name: str, prefix: str) -> str:
        def free(candidate: str) -> bool:
            return (
                candidate not in self.metrics
                and candidate not in self.reserved.metrics
                and self.kinds.get(candidate, _MEASURE) == _MEASURE
            )

        claimed = claim(element_name(name), prefix, free)
        self.metrics.add(claimed)
        return claimed

    def label(self, label: str | None, qualifier: str) -> str | None:
        """``label``, qualified when another metric or model has it, ``None``
        when that is taken too."""
        if not label:
            return None
        for candidate in (label, f"{label} ({qualifier})"):
            if candidate not in self.labels and candidate not in self.reserved.labels:
                self.labels.add(candidate)
                return candidate
        return None


@dataclass
class _Table:
    """A table while its model is made."""

    table: SourceTable
    model: Model
    #: Columns a definition may read: not PII, addressable.
    usable: dict[str, SourceColumn]
    #: Columns an entity may read: ``usable`` and the keys tagged PII.
    keys: dict[str, SourceColumn] = field(default_factory=dict)
    #: What its measures may aggregate by (:func:`_time_choices`).
    times: list[str] = field(default_factory=list)
    #: The parent's time its measures take, ``<entity>__<dimension>``.
    time_path: str | None = None
    #: The previous file's model of its feature group.
    previous: Mapping[str, Any] = field(default_factory=dict)
    #: The previous file's simple metrics, by the measure they read.
    previous_metrics: dict[str, Mapping[str, Any]] = field(default_factory=dict)
    proposal: TableProposal | None = None

    @property
    def notes(self) -> Mapping[str, Any]:
        """What the previous file recorded of the model's choices."""
        meta = (self.previous.get("config") or {}).get("meta") or {}
        found = meta.get(NOTES)
        return found if isinstance(found, Mapping) else {}

    @property
    def previous_measures(self) -> list[Mapping[str, Any]]:
        return _items(self.previous, "measures")


def _usable(table: SourceTable) -> dict[str, SourceColumn]:
    return {c.name: c for c in table.columns if not c.pii and c.addressable}


def _keys(table: SourceTable, joins: Sequence[Join]) -> dict[str, SourceColumn]:
    """The addressable columns of ``table`` an entity may read: what
    :func:`_usable` gives, and its keys tagged PII, a single-column primary
    key and the columns of semantic foreign keys from or to it."""
    names = (
        {key.lower() for key in table.primary_key}
        if len(table.primary_key) == 1
        else set()
    )
    for join in joins:
        if join.table == table.name:
            names.add(join.column.lower())
        if join.target == table.name:
            names.add(join.target_column.lower())
    return {
        c.name: c
        for c in table.columns
        if c.addressable and (not c.pii or c.name.lower() in names)
    }


def generate(
    schema: Schema,
    *,
    reserved_names: Reserved | None = None,
    previous: Previous | None = None,
    ask: Ask | None = None,
    saved_queries: Sequence[Mapping[str, Any]] = (),
    header: str = "",
) -> Generated:
    """The generated file's definitions for ``schema``.

    ``reserved_names`` are the other files' names, ``previous`` what the
    stored generated file defined, ``ask`` the strong model, without which
    only the definitions that need no model are made, and ``saved_queries``
    the saved queries to carry, as
    :func:`~auto_ontology.hopsworks.semantic_bridge.saved_query` makes them.
    Never raises for a model's reply: one it cannot use is a report line.
    """
    schema = _referencing_pii(schema)
    names = _Names(reserved_names or Reserved())
    out = Generated(header=header)
    tables = _models(schema, names, previous or Previous(), out)
    out.models = [item.model for item in tables]
    # The models of the previous file name their elements first: a feature
    # group added since, sorted before them, would otherwise take a name
    # they had, and a metric would be renamed under its saved queries.
    kept_first = sorted(tables, key=lambda item: not item.previous)
    _entities(schema, kept_first, names, out)
    for item in kept_first:
        _dimensions(item, names, out)
    for item in tables:
        item.times = _time_choices(item, tables)
    _ask_tables(tables, ask, out)
    for item in kept_first:
        _choose_time(item, out)
        _measures(item, names, out)
    _cross_metrics(out, names, previous or Previous(), ask)
    taken = set(names.reserved.saved_queries)
    pii_keys = _pii_entities(tables)
    for query in saved_queries:
        if str(query["name"]) in taken:
            out.report.append(
                f"saved query {query['name']} left out: its name is taken"
            )
            continue
        entity = _groups_or_filters_by(query, pii_keys)
        if entity is not None:
            out.report.append(
                f"saved query {query['name']} left out: it groups or filters by "
                f"{entity}, whose key is tagged PII"
            )
            continue
        taken.add(str(query["name"]))
        out.saved_queries.append(dict(query))
    return out


def _pii_entities(tables: Iterable[_Table]) -> set[str]:
    """The entities over a key tagged PII, which only join."""
    return {
        entity.name
        for item in tables
        for entity in item.model.entities
        if (column := item.table.column(entity.column)) is not None and column.pii
    }


#: An element a saved query refers to: ``Entity('customer')``,
#: ``Dimension('order__customer')``.
_REFERENCE = re.compile(r"(?:Entity|Dimension|TimeDimension)\(\s*'([^']+)'")


def _groups_or_filters_by(query: Mapping[str, Any], entities: set[str]) -> str | None:
    """The first of ``entities`` that ``query``, a saved query, groups,
    filters or orders by, or ``None``."""
    for name in _REFERENCE.findall(json.dumps(query.get("query_params") or {})):
        last = name.rpartition("__")[2]
        if last in entities:
            return last
    return None


def _referencing_pii(schema: Schema) -> Schema:
    """``schema`` with each column that a semantic foreign key points at a
    column tagged PII marked as PII too: it holds the same values."""
    tables = {t.name: t for t in schema.tables}
    tainted: dict[str, set[str]] = {}
    for join in schema.joins:
        target = tables.get(join.target)
        column = target.column(join.target_column) if target is not None else None
        if column is not None and column.pii:
            tainted.setdefault(join.table, set()).add(join.column.lower())
    if not tainted:
        return schema
    return Schema(
        tuple(
            SourceTable(
                **{
                    **vars(table),
                    "columns": tuple(
                        SourceColumn(**{**vars(c), "pii": True})
                        if c.name.lower() in tainted.get(table.name, ())
                        else c
                        for c in table.columns
                    ),
                }
            )
            for table in schema.tables
        ),
        schema.joins,
    )


def _models(
    schema: Schema, names: _Names, previous: Previous, out: Generated
) -> list[_Table]:
    made: list[_Table] = []
    for table in sorted(schema.tables, key=lambda t: (t.name, t.version)):
        event = table.column(table.event_time) if table.event_time else None
        if event is not None and event.pii:
            out.report.append(
                f"feature group {table.name} has no semantic model: its event time "
                f"{event.name} is tagged PII, and the compiler adds a time "
                "dimension for an event time by itself"
            )
            continue
        for column in table.columns:
            if not column.addressable and not column.pii:
                out.report.append(
                    f"{table.name}.{column.name} is left out: Trino reads it as "
                    f"{column.source_column}, and the semantic layer addresses a "
                    "column by its feature's name"
                )
        stored = previous.models.get(table.name) or {}
        measures = {str(m.get("name")) for m in _items(stored, "measures")}
        name = names.model(table)
        made.append(
            _Table(
                table,
                Model(
                    name, table, names.label(table.term, table.name), table.description
                ),
                _usable(table),
                _keys(table, schema.joins),
                previous=stored,
                previous_metrics={
                    str((metric.get("type_params") or {}).get("measure")): metric
                    for metric in previous.metrics
                    if metric.get("type") == "simple"
                    and (metric.get("type_params") or {}).get("measure") in measures
                },
            )
        )
    return made


def _entities(
    schema: Schema, tables: list[_Table], names: _Names, out: Generated
) -> None:
    """A primary entity per single-column key, named before anything else so
    that no dimension or measure takes a name a join needs; then a foreign
    entity per join, named as the key it points at."""
    for item in tables:
        key = item.table.primary_key
        column = item.keys.get(_named(item, key[0])) if len(key) == 1 else None
        if column is not None and dimension_type(column.data_type) is not None:
            primary = names.primary(
                item.model.name, entity_name(column.name, item.model.name)
            )
            item.model.entities.append(Entity(primary, PRIMARY, column.name))
            continue
        if len(key) == 1 and item.table.column(key[0]) is not None:
            out.report.append(
                f"{item.table.name} has no primary entity over its key {key[0]}: "
                "the key cannot be read"
            )
        item.model.primary_entity = names.primary(item.model.name, item.model.name)
    by_name = {item.table.name: item for item in tables}
    for join in sorted(schema.joins, key=lambda j: (j.table, j.column, j.target)):
        source, target = by_name.get(join.table), by_name.get(join.target)
        if source is None or target is None:
            continue
        why = _join_refused(join, source, target)
        if why is not None:
            out.report.append(
                f"join {join.table}.{join.column} to {join.target} left out: {why}"
            )
            continue
        entity = str(target.model.joinable)
        source.model.entities.append(
            Entity(entity, FOREIGN, _named(source, join.column))
        )
        names.taken[source.model.name].add(entity)


def _named(item: _Table, name: str) -> str:
    """The feature ``name`` names, whatever its case."""
    found = item.table.column(name)
    return found.name if found is not None else name


def _join_refused(join: Join, source: _Table, target: _Table) -> str | None:
    column = source.table.column(join.column)
    if column is None:
        return "the column is gone"
    if column.name not in source.keys:
        return f"{column.name} cannot be read"
    entity = target.model.joinable
    key = target.table.primary_key
    if entity is None or len(key) != 1 or key[0].lower() != join.target_column.lower():
        return f"{join.target}.{join.target_column} is not the key of a primary entity"
    if entity == source.model.joinable:
        return "a table that joins itself has one entity for both ends"
    if source.table.primary_key == (column.name,):
        return f"{column.name} is the key of {join.table} itself"
    if any(e.name == entity for e in source.model.entities):
        return f"{join.table} joins {join.target} through another column already"
    if any(e.column == column.name for e in source.model.entities):
        return f"{column.name} is an entity of {join.table} already"
    return None


def _dimensions(item: _Table, names: _Names, out: Generated) -> None:
    """A dimension per column that is no key and no entity, named after its
    column attribute."""
    keys = {e.column for e in item.model.entities} | set(item.table.primary_key)
    primary = item.model.primary
    for column in item.table.columns:
        if column.name in keys or column.name not in item.usable:
            continue
        kind = dimension_type(column.data_type)
        if kind is None:
            out.report.append(
                f"{item.table.name}.{column.name} has no dimension: the gateway "
                f"cannot return a {column.data_type} value"
            )
            continue
        name = names.element(
            item.model.name, primary, element_name(column.label or column.name), kind
        )
        item.model.dimensions.append(
            Dimension(name, kind, column.name, column.label, column.description)
        )


def _time_choices(item: _Table, tables: Sequence[_Table]) -> list[str]:
    """What a measure of ``item`` may aggregate by: its own time dimensions,
    else the time dimensions of the models one to-one entity away, as
    ``<entity>__<dimension>``."""
    own = [d.name for d in item.model.time_dimensions()]
    if own:
        return own
    parents = {t.model.joinable: t.model for t in tables if t.model.joinable}
    found = []
    for entity in item.model.entities:
        parent = parents.get(entity.name) if entity.type == FOREIGN else None
        if parent is not None:
            found += [f"{entity.name}__{d.name}" for d in parent.time_dimensions()]
    return found


def _event_time(item: _Table) -> str | None:
    """The time dimension over the feature group's event time."""
    event = (item.table.event_time or "").lower()
    return next(
        (d.name for d in item.model.time_dimensions() if d.column.lower() == event),
        None,
    )


def _offered(item: _Table) -> list[SourceColumn]:
    return [c for c in item.usable.values() if dimension_type(c.data_type) is not None]


def _ask_tables(tables: list[_Table], ask: Ask | None, out: Generated) -> None:
    """Ask the model, all at once, about each table it has not been asked
    about before, and each whose time has to be chosen again."""
    if ask is None:
        return

    def needs(item: _Table) -> bool:
        if not item.notes.get("proposed"):
            return bool(_offered(item))
        return (
            len(item.times) > 1
            and item.notes.get("time") not in item.times
            and _event_time(item) is None
        )

    wanted = [item for item in tables if needs(item)]

    def one(item: _Table) -> TableProposal | None:
        try:
            return ask(
                table_prompt(item.table, _offered(item), item.times), TableProposal
            )
        except Exception:
            logger.exception("The model call for %s failed", item.table.name)
            return None

    with ThreadPoolExecutor(max_workers=ASK_WORKERS) as pool:
        for item, reply in zip(wanted, pool.map(one, wanted), strict=True):
            item.proposal = reply
            if reply is None:
                out.report.append(f"{item.table.name}: the model proposed nothing")


def _choose_time(item: _Table, out: Generated) -> None:
    """The model's own agg time dimension, or the parent's time its measures
    take, recorded with why in the model's notes; none when it has neither."""
    notes: dict[str, Any] = {}
    if item.proposal is not None or item.notes.get("proposed"):
        notes["proposed"] = True
    if item.times:
        chosen, why = _chosen_time(item)
        if "__" in chosen:
            item.time_path = chosen
        else:
            item.model.agg_time = chosen
        if len(item.times) > 1 or item.time_path:
            notes.update(time=chosen, time_reason=why)
            out.report.append(f"{item.model.name} aggregates by {chosen}: {why}")
    item.model.notes = notes


def _chosen_time(item: _Table) -> tuple[str, str]:
    event = _event_time(item)
    if event is not None:
        return event, "it is the feature group's event time"
    if len(item.times) == 1:
        return item.times[0], "it is the only one"
    stored = item.notes.get("time")
    if stored in item.times:
        return str(stored), str(item.notes.get("time_reason") or "chosen before")
    proposed = item.proposal.time if item.proposal is not None else None
    if proposed in item.times:
        reason = item.proposal.time_reason if item.proposal is not None else None
        return str(proposed), reason or "the model chose it"
    return item.times[0], "the first one: the model chose none"


def _reads_as(agg: str, expr: str, key: str | None) -> tuple[str, str]:
    """``(agg, expr)`` as the layer computes them: the expression without the
    parentheses around the whole of it, and a count of ``key``, a column
    that holds each value once, as its distinct count."""
    tree = _parse(expr)
    while isinstance(tree, exp.Paren):
        tree = tree.this
    text = tree.sql(dialect="trino") if tree is not None else expr
    if agg == "count" and key is not None and text == column_expr(key):
        agg = "count_distinct"
    return agg, text


def _measures(item: _Table, names: _Names, out: Generated) -> None:
    """The distinct count of the key, the previous file's measures that still
    hold, and the model's proposals; each with a simple metric. A measure
    that reads as one made before it is left out, so the name made first,
    and kept from one file to the next, stays."""
    model = item.model
    keys = {e.column for e in model.entities} | set(item.table.primary_key)
    primary = next((e for e in model.entities if e.type == PRIMARY), None)
    # With an event time a feature group can hold a key on several rows.
    unique = primary.column if primary and not item.table.event_time else None
    seen: dict[tuple[str, str], str] = {}

    def add(
        name: str,
        agg: str,
        expr: str,
        label: str | None,
        description: str | None,
    ) -> None:
        made = measure_expression(
            expr,
            agg,
            item.table,
            keys,
            counted_key=primary.column if primary is not None else None,
        )
        if isinstance(made, str):
            out.report.append(f"measure {model.name}.{name} left out: {made}")
            return
        text, columns = made
        reads = _reads_as(agg, text, unique)
        if reads in seen:
            if seen[reads] != name:
                out.report.append(
                    f"measure {model.name}.{name} left out: it reads as "
                    f"{seen[reads]} does"
                )
            return
        measure = Measure(
            names.element(model.name, model.primary, element_name(name), _MEASURE),
            agg,
            text,
            columns,
            label,
            description,
            item.time_path,
        )
        seen[reads] = measure.name
        model.measures.append(measure)
        _simple_metric(measure, model, names, out, item.previous_metrics.get(name))

    stored = item.previous_measures
    if primary is not None:
        counted = next(
            (
                m
                for m in stored
                if m.get("agg") == "count_distinct"
                and m.get("expr", m.get("name")) == column_expr(primary.column)
            ),
            None,
        )
        noun = item.table.term or item.table.name
        add(
            str(counted["name"]) if counted else f"{primary.name}_count",
            "count_distinct",
            primary.column,
            f"{noun} count",
            f"The number of distinct {primary.column} values of {item.table.name}.",
        )
    for measure in stored:
        add(
            str(measure.get("name")),
            str(measure.get("agg") or ""),
            str(measure.get("expr") or measure.get("name")),
            measure.get("label"),
            measure.get("description"),
        )
    if item.proposal is None or item.notes.get("proposed"):
        return
    for proposed in item.proposal.measures[:MAX_TABLE_MEASURES]:
        add(
            proposed.name,
            proposed.agg.strip().lower(),
            proposed.expr,
            _clip(proposed.label, 120) or None,
            _clip(proposed.description, 500) or None,
        )


def _simple_metric(
    measure: Measure,
    model: Model,
    names: _Names,
    out: Generated,
    stored: Mapping[str, Any] | None,
) -> None:
    """The simple metric of ``measure``, named and described as the previous
    file's ``stored`` one when there was one."""
    stored = stored or {}
    out.metrics.append(
        Metric(
            names.metric(str(stored.get("name") or measure.name), model.name),
            "simple",
            names.label(
                stored.get("label") or measure.label, model.label or model.name
            ),
            stored.get("description") or measure.description,
            measure=measure.name,
        )
    )


def _cross_metrics(
    out: Generated, names: _Names, previous: Previous, ask: Ask | None
) -> None:
    """The ratio and derived metrics: the previous file's whose inputs are
    still defined, else what the model proposes."""
    simple = {m.name: m for m in out.metrics}
    kept = [
        _cross(stored, simple, names, out)
        for stored in previous.metrics
        if stored.get("type") in ("ratio", "derived")
    ]
    if any(kept) or ask is None or len(simple) < 2:
        return
    owners = [
        (metric, model)
        for metric in simple.values()
        if (model := out.model_of_measure(metric.measure or "")) is not None
    ]
    try:
        reply = ask(metrics_prompt(owners), MetricProposals)
    except Exception:
        logger.exception("The model call for ratio and derived metrics failed")
        reply = None
    if reply is None:
        out.report.append("the model proposed no ratio or derived metric")
        return
    for proposed in reply.metrics[:MAX_CROSS_METRICS]:
        _cross(
            {
                "name": proposed.name,
                "label": proposed.label,
                "description": proposed.description,
                "type": proposed.kind.strip().lower(),
                "type_params": {
                    "numerator": proposed.numerator,
                    "denominator": proposed.denominator,
                    "expr": proposed.expr,
                    "metrics": [{"name": name} for name in proposed.metrics],
                },
            },
            simple,
            names,
            out,
        )


def _cross(
    stored: Mapping[str, Any],
    simple: Mapping[str, Metric],
    names: _Names,
    out: Generated,
) -> bool:
    """Add the ratio or derived metric ``stored`` describes when it reads
    only ``simple`` metrics; whether it was added."""
    params = stored.get("type_params") or {}
    name, kind = str(stored.get("name")), str(stored.get("type"))
    numerator = denominator = expr = None
    if kind == "ratio":
        numerator = str(params.get("numerator") or "")
        denominator = str(params.get("denominator") or "")
        inputs: tuple[str, ...] = (numerator, denominator)
        refused = numerator == denominator
    elif kind == "derived":
        inputs = tuple(
            str(m.get("name") if isinstance(m, Mapping) else m)
            for m in params.get("metrics") or ()
        )
        expr = derived_expression(str(params.get("expr") or ""), inputs)
        refused = not inputs or expr is None
    else:
        out.report.append(f"metric {name} left out: no metric type {kind}")
        return False
    if refused or any(i not in simple for i in inputs):
        out.report.append(
            f"metric {name} left out: it is not a {kind} of defined metrics"
        )
        return False
    same = next(
        (
            metric.name
            for metric in out.metrics
            if (metric.type, metric.numerator, metric.denominator, metric.expr)
            == (kind, numerator, denominator, expr)
        ),
        None,
    )
    if same is not None:
        out.report.append(f"metric {name} left out: it reads as {same} does")
        return False
    out.metrics.append(
        Metric(
            names.metric(name, "metric"),
            kind,
            names.label(_clip(stored.get("label") or "", 120) or None, kind),
            _clip(stored.get("description") or "", 500) or None,
            numerator=numerator,
            denominator=denominator,
            expr=expr,
            inputs=inputs,
        )
    )
    return True


def _described(
    own: str | None, origin: str | None, semantic: str | None, certified: bool
) -> str | None:
    """The description a model or a dimension gets: a document's
    description of its table or column (HWORKS-3942) unless its Term's or
    attribute's is certified, else that one, else its own."""
    if origin == "document" and own and not certified:
        return own
    return semantic or own


def read_schema(
    database_name: str, event_times: Mapping[str, str | None] | None = None
) -> Schema:
    """The :class:`Schema` of the feature groups the bound graph files under
    ``database_name``, the system's feature store, with each feature group's
    event time from ``event_times`` (by name), which the graph does not
    hold."""
    from auto_ontology.dal.attributes import fetch_semantic_fk_join_groups
    from auto_ontology.dal.metrics import fetch_semantic_tables
    from auto_ontology.utils.sample_values import stringify_sample_values

    event_times = event_times or {}
    rows = fetch_semantic_tables(database_name)
    groups = {row["id"]: str(row["feature_group"]) for row in rows}
    tables = []
    for row in rows:
        group = groups[row["id"]]
        store = row["feature_store"]
        tables.append(
            SourceTable(
                name=group,
                version=int(row["feature_group_version"] or 1),
                columns=tuple(
                    SourceColumn(
                        name=str(column["name"]),
                        data_type=column["data_type"],
                        label=column["attribute"],
                        description=_described(
                            column["description"],
                            column.get("description_origin"),
                            column["attribute_description"],
                            column.get("attribute_certified", False),
                        ),
                        pii=bool(column["pii"]),
                        source_column=column["source_column"],
                        samples=tuple(
                            stringify_sample_values(
                                column["sample_values"], max_len=_SAMPLE_CHARS
                            )
                            or ()
                        ),
                    )
                    for column in row["columns"]
                ),
                primary_key=tuple(row["pk"] or ()),
                event_time=event_times.get(group),
                feature_store=store if store and store != database_name else None,
                term=row["term"],
                description=_described(
                    row["description"],
                    row.get("description_origin"),
                    row["term_description"],
                    row.get("term_certified", False),
                ),
            )
        )
    joins = tuple(
        Join(
            groups[link["source_table_id"]],
            str(link["source_column_name"]),
            groups[link["target_table_id"]],
            str(link["target_column_name"]),
        )
        for link in fetch_semantic_fk_join_groups(database_name)
        if link["use_in_join_paths"]
        and link["source_table_id"] in groups
        and link["target_table_id"] in groups
    )
    return Schema(tuple(tables), joins)
