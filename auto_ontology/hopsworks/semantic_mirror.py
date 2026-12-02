# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The graph mirrors the build the semantic layer serves, by reference
(plan D41).

:func:`mirror` reads the one build the gateway serves and its artifact,
which is immutable and holds every definition file and each semantic model's
relation, and writes from it alone, so that two builds are never mixed:
``Table.semantic_model``, ``Column.dimension`` for each dimension and entity
whose expression is one column, and a ``Metric`` per metric with what it
reads (:func:`auto_ontology.dal.metrics.replace_semantic_mirror`). A build
whose files and relations have the digest the graph mirrors already is not
written: the build id moves whenever any feature group or catalog of the
project changes, with an identical artifact (spike S2).

It runs after a publication (:mod:`auto_ontology.hopsworks.semantic_publish`)
and in the app when the gateway serves another build
(:class:`SemanticWatch`), and in either case writes one generation of the
graph. Definitions a person wrote in Hopsworks are mirrored the same way.

An entity over a column tagged PII (:func:`personal_entities`), and every
foreign entity of the same name, which points at that key, gets no
``Column.dimension``: it still joins and counts its own table, but its
values are never a group-by (plan D46, revised for keys). Which entities
those are is part of what the mirror compares, so a key tagged or untagged
since makes it write again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import sqlglot
import sqlglot.expressions as exp
import yaml

from auto_ontology.dal.metrics import (
    MirroredMetric,
    fetch_pii_feature_columns,
    replace_semantic_mirror,
    semantic_mirror_state,
)
from auto_ontology.hopsworks.semantic_generate import GENERATED
from auto_ontology.hopsworks.semantic_project import Project, status_of
from auto_ontology.store import context, graph_schema, provenance
from auto_ontology.store.errors import LeaseHeldError
from auto_ontology.store.provenance import Source

logger = logging.getLogger(__name__)

#: Where the app keeps the definitions drafted in chat (plan D43).
DRAFTED = "models/drafted/"
#: Seconds between two of the app's looks at the served build.
WATCH_SECONDS = 60.0


def digest(artifact: Mapping[str, Any], personal: Iterable[str] = ()) -> str:
    """What the mirror reads of a build: its files and its relations, and
    the entities over personal data when there are any."""
    files = sorted(
        [str(f.get("path")), str(f.get("content"))] for f in artifact.get("files") or ()
    )
    document: dict[str, Any] = {
        "files": files,
        "relations": artifact.get("relations") or {},
    }
    if personal:
        document["personal_entities"] = sorted(personal)
    return hashlib.sha256(
        json.dumps(document, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@dataclass
class _Element:
    """A semantic model, measure or metric of the build, with the file that
    defines it."""

    definition: Mapping[str, Any]
    file: str


@dataclass
class Definitions:
    """What one build defines, as the graph mirrors it."""

    #: Feature group id to the semantic model over it.
    semantic_models: dict[int, str] = field(default_factory=dict)
    #: ``(feature group id, feature)`` to the group-by over it.
    dimensions: dict[tuple[int, str], str] = field(default_factory=dict)
    metrics: list[MirroredMetric] = field(default_factory=list)


def _origin(path: str) -> str:
    if path == GENERATED:
        return "generated"
    if path.startswith(DRAFTED):
        return "drafted"
    return "authored"


def _model_paths(artifact: Mapping[str, Any]) -> tuple[str, ...] | None:
    """The directories a ``DBT`` build reads, ``None`` for a format that
    reads every file."""
    if str(artifact.get("format") or "").upper() != "DBT":
        return None
    for found in artifact.get("files") or ():
        if found.get("path") == "dbt_project.yml":
            try:
                project = yaml.safe_load(found.get("content") or "") or {}
            except yaml.YAMLError:
                break
            paths = project.get("model-paths") if isinstance(project, dict) else None
            if isinstance(paths, list) and paths:
                return tuple(str(p).strip("/") + "/" for p in paths)
    return ("models/",)


def _documents(artifact: Mapping[str, Any]) -> Iterable[tuple[str, Any]]:
    paths = _model_paths(artifact)
    for found in artifact.get("files") or ():
        path = str(found.get("path") or "")
        if paths is not None and not path.startswith(paths):
            continue
        content = str(found.get("content") or "")
        try:
            if path.endswith(".json"):
                yield path, json.loads(content)
                continue
            for document in yaml.safe_load_all(content):
                yield path, document
        except (ValueError, yaml.YAMLError):
            logger.warning("Definition file %s of the build does not parse", path)


def _mappings(document: Any, many: str, one: str) -> list[Mapping[str, Any]]:
    if not isinstance(document, Mapping):
        return []
    found = list(document.get(many) or [])
    if isinstance(document.get(one), Mapping):
        found.append(document[one])
    return [item for item in found if isinstance(item, Mapping)]


def _unquoted(text: str) -> str:
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] == '"':
        return text[1:-1].replace('""', '"')
    return text


_WORD = re.compile(r"\w+")


def _column(expr: Any, name: str, columns: Mapping[str, str]) -> str | None:
    """The relation's column an element's expression is, when it is one
    column; ``columns`` by lower-cased name."""
    text = _unquoted(str(expr if expr is not None else name))
    found = columns.get(text.lower())
    if found is not None:
        return found
    try:
        tree = sqlglot.parse_one(text, read="trino")
    except (sqlglot.errors.SqlglotError, ValueError):
        return None
    return columns.get(tree.name.lower()) if isinstance(tree, exp.Column) else None


def _read_columns(expr: Any, name: str, columns: Mapping[str, str]) -> list[str]:
    """The relation's columns an expression reads."""
    single = _column(expr, name, columns)
    if single is not None:
        return [single]
    try:
        tree = sqlglot.parse_one(str(expr), read="trino")
    except (sqlglot.errors.SqlglotError, ValueError):
        return []
    found = [columns.get(c.name.lower()) for c in tree.find_all(exp.Column)]
    return sorted({c for c in found if c is not None})


def _name(reference: Any) -> str | None:
    if isinstance(reference, Mapping):
        reference = reference.get("name")
    return str(reference) if reference else None


def _models_and_metrics(
    artifact: Mapping[str, Any],
) -> tuple[dict[str, _Element], dict[str, _Element]]:
    models: dict[str, _Element] = {}
    metrics: dict[str, _Element] = {}
    for path, document in _documents(artifact):
        for model in _mappings(document, "semantic_models", "semantic_model"):
            models.setdefault(str(model.get("name", "")).lower(), _Element(model, path))
        for metric in _mappings(document, "metrics", "metric"):
            metrics.setdefault(
                str(metric.get("name", "")).lower(), _Element(metric, path)
            )
    return models, metrics


def entity_columns(artifact: Mapping[str, Any]) -> dict[str, set[tuple[int, str]]]:
    """Each entity of the build, by name, to the ``(feature group id,
    lower-cased column)`` its expression is in every semantic model that has
    it, primary or foreign: a foreign entity has the name of the key it
    points at."""
    models, _ = _models_and_metrics(artifact)
    relations = artifact.get("relations") or {}
    found: dict[str, set[tuple[int, str]]] = {}
    for name, model in models.items():
        relation = relations.get(name) or relations.get(model.definition.get("name"))
        group = (relation or {}).get("featureGroupId")
        if group is None:
            continue
        columns = {str(c).lower(): str(c) for c in (relation.get("columns") or {})}
        for entity in model.definition.get("entities") or ():
            if not isinstance(entity, Mapping) or not entity.get("name"):
                continue
            column = _column(entity.get("expr"), str(entity["name"]), columns)
            if column is not None:
                found.setdefault(str(entity["name"]).lower(), set()).add(
                    (int(group), column.lower())
                )
    return found


def dimension_columns(artifact: Mapping[str, Any]) -> dict[str, set[tuple[int, str]]]:
    """Each dimension of the build, as ``<entity>__<dimension>`` for every
    entity a query can reach its semantic model by (its primary, unique and
    natural ones, not a foreign one, which points at another model), to
    the ``(feature group id, lower-cased column)`` its expression reads."""
    models, _ = _models_and_metrics(artifact)
    relations = artifact.get("relations") or {}
    found: dict[str, set[tuple[int, str]]] = {}
    for name, model in models.items():
        definition = model.definition
        relation = relations.get(name) or relations.get(definition.get("name"))
        group = (relation or {}).get("featureGroupId")
        if group is None:
            continue
        columns = {str(c).lower(): str(c) for c in (relation.get("columns") or {})}
        reached = {
            str(entity["name"]).lower()
            for entity in definition.get("entities") or ()
            if isinstance(entity, Mapping)
            and entity.get("name")
            and str(entity.get("type", "")).lower() != "foreign"
        }
        if primary := _name(definition.get("primary_entity")):
            reached.add(primary.lower())
        for dimension in definition.get("dimensions") or ():
            if not isinstance(dimension, Mapping) or not dimension.get("name"):
                continue
            own = str(dimension["name"])
            expr = dimension.get("expr")
            # Every column an expression sqlglot cannot parse has a word of.
            read = {
                (int(group), column.lower())
                for column in _read_columns(expr, own, columns)
                or columns.keys() & set(_WORD.findall(str(expr or "").lower()))
            }
            for entity in reached if read else ():
                found.setdefault(f"{entity}__{own.lower()}", set()).update(read)
    return found


def computation(model: Any, agg: Any, expr: Any) -> tuple[str, str, str]:
    """What a simple metric computes, comparable across spellings:
    lower-cased, its expression without spaces or double quotes."""
    aggregation = str(agg or "").lower()
    return (
        str(model or "").lower(),
        "average" if aggregation == "avg" else aggregation,
        "".join(ch for ch in str(expr or "").lower() if not ch.isspace() and ch != '"'),
    )


def computed_metrics(artifact: Mapping[str, Any]) -> dict[tuple[str, str, str], str]:
    """Each simple metric of the build without a filter, by its
    :func:`computation`; the first by file order when two compute the
    same."""
    models, metrics = _models_and_metrics(artifact)
    measures: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for model in models.values():
        for measure in model.definition.get("measures") or ():
            if isinstance(measure, Mapping) and measure.get("name"):
                measures.setdefault(
                    str(measure["name"]).lower(),
                    (str(model.definition.get("name") or ""), measure),
                )
    found: dict[tuple[str, str, str], str] = {}
    for name, metric in metrics.items():
        definition = metric.definition
        params = definition.get("type_params") or {}
        if (
            str(definition.get("type") or "").lower() != "simple"
            or definition.get("filter")
            or not isinstance(params, Mapping)
        ):
            continue
        inline = params.get("metric_aggregation_params")
        if isinstance(inline, Mapping):
            key = computation(
                inline.get("semantic_model"),
                inline.get("agg"),
                params.get("expr") or name,
            )
        else:
            reference = params.get("measure")
            if isinstance(reference, Mapping) and reference.get("filter"):
                continue
            measure_name = _name(reference)
            owned = measures.get(measure_name.lower()) if measure_name else None
            if owned is None:
                continue
            model_name, measure = owned
            key = computation(
                model_name, measure.get("agg"), measure.get("expr") or measure["name"]
            )
        found.setdefault(key, str(definition.get("name") or name))
    return found


def personal_entities(
    columns: Mapping[str, set[tuple[int, str]]], tagged: set[tuple[int, str]]
) -> set[str]:
    """The names of ``columns`` with a column in ``tagged``, the ``(feature
    group id, lower-cased column)`` of the columns tagged PII: of
    :func:`entity_columns`, the keys whose values are personal, primary or
    foreign; of :func:`dimension_columns`, the dimensions over such a
    column."""
    return {name for name, found in columns.items() if found & tagged}


def definitions(
    artifact: Mapping[str, Any], personal: Iterable[str] = ()
) -> Definitions:
    """What the build whose artifact is ``artifact`` defines, from the
    artifact alone; the entities ``personal`` names get no column."""
    relations = artifact.get("relations") or {}
    models, metrics = _models_and_metrics(artifact)
    withheld = {name.lower() for name in personal}
    out = Definitions()
    measures: dict[str, tuple[_Element, Mapping[str, Any], int, dict[str, str]]] = {}
    groups: dict[int, list[tuple[bool, str]]] = {}
    model_groups: dict[str, tuple[int, dict[str, str]]] = {}
    candidates: dict[tuple[int, str], list[tuple[bool, bool, str]]] = {}
    for name, model in models.items():
        relation = relations.get(name) or relations.get(model.definition.get("name"))
        group = (relation or {}).get("featureGroupId")
        if group is None:
            continue
        group = int(group)
        columns = {str(c).lower(): str(c) for c in (relation.get("columns") or {})}
        generated = model.file == GENERATED
        groups.setdefault(group, []).append((not generated, name))
        model_groups[name] = (group, columns)
        definition = model.definition
        entities = [
            e for e in definition.get("entities") or () if isinstance(e, Mapping)
        ]
        primary = next(
            (_name(e) for e in entities if str(e.get("type", "")).lower() == "primary"),
            None,
        ) or _name(definition.get("primary_entity"))
        for entity in entities:
            if str(entity.get("name")).lower() in withheld:
                continue
            column = _column(entity.get("expr"), str(entity.get("name")), columns)
            if column is not None:
                candidates.setdefault((group, column), []).append(
                    (not generated, True, str(entity.get("name")).lower())
                )
        for dimension in definition.get("dimensions") or ():
            if not isinstance(dimension, Mapping) or primary is None:
                continue
            column = _column(dimension.get("expr"), str(dimension.get("name")), columns)
            if column is not None:
                candidates.setdefault((group, column), []).append(
                    (
                        not generated,
                        False,
                        f"{primary}__{dimension.get('name')}".lower(),
                    )
                )
        for measure in definition.get("measures") or ():
            if isinstance(measure, Mapping) and measure.get("name"):
                measures[str(measure["name"]).lower()] = (
                    model,
                    measure,
                    group,
                    columns,
                )
                if measure.get("create_metric"):
                    metrics.setdefault(
                        str(measure["name"]).lower(),
                        _Element(
                            {
                                "name": measure["name"],
                                "type": "simple",
                                "label": measure.get("label"),
                                "description": measure.get("description"),
                                "type_params": {"measure": measure["name"]},
                            },
                            model.file,
                        ),
                    )
    out.semantic_models = {
        group: sorted(found)[0][1] for group, found in groups.items()
    }
    out.dimensions = {key: sorted(found)[0][2] for key, found in candidates.items()}
    resolved: dict[str, tuple[str, set[tuple[int, str | None]]]] = {}

    def resolve(
        name: str, seen: frozenset[str] = frozenset()
    ) -> tuple[str, set[tuple[int, str | None]]]:
        """The fingerprint of metric ``name`` and what it reads."""
        if name in resolved:
            return resolved[name]
        element = metrics.get(name)
        if element is None or name in seen:
            return hashlib.sha256(name.encode()).hexdigest(), set()
        definition = element.definition
        params = definition.get("type_params") or {}
        reads: set[tuple[int, str | None]] = set()
        parts: list[Any] = [definition]
        for measure_name in _measure_inputs(params):
            found = measures.get(measure_name.lower())
            if found is None:
                continue
            _, measure, group, columns = found
            reads.add((group, None))
            reads |= {
                (group, c)
                for c in _read_columns(
                    measure.get("expr"), str(measure.get("name")), columns
                )
            }
            parts.append({"measure": measure, "feature_group": group})
        aggregation = params.get("metric_aggregation_params")
        if isinstance(aggregation, Mapping) and aggregation.get("semantic_model"):
            target = model_groups.get(str(aggregation["semantic_model"]).lower())
            if target is not None:
                group, columns = target
                reads.add((group, None))
                expr = params.get("expr")
                if expr is not None:
                    reads |= {(group, c) for c in _read_columns(expr, "", columns)}
                parts.append({"feature_group": group})
        for metric_name in _metric_inputs(params):
            fingerprint, more = resolve(metric_name.lower(), seen | {name})
            reads |= more
            parts.append({"metric": metric_name, "fingerprint": fingerprint})
        fingerprint = hashlib.sha256(
            json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        resolved[name] = (fingerprint, reads)
        return resolved[name]

    for name, element in sorted(metrics.items()):
        definition = element.definition
        fingerprint, reads = resolve(name)
        out.metrics.append(
            MirroredMetric(
                name=name,
                label=_text(definition.get("label")) or name,
                description=_text(definition.get("description")),
                type=str(definition.get("type") or "simple").lower(),
                origin=_origin(element.file),
                fingerprint=fingerprint,
                reads=tuple(sorted(reads, key=lambda r: (r[0], r[1] or ""))),
            )
        )
    return out


def _text(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


def _measure_inputs(params: Mapping[str, Any]) -> list[str]:
    """The measures a metric's parameters read."""
    found = [_name(params.get("measure"))]
    conversion = params.get("conversion_type_params") or {}
    if isinstance(conversion, Mapping):
        found += [
            _name(conversion.get("base_measure")),
            _name(conversion.get("conversion_measure")),
        ]
    return [name for name in found if name]


def _metric_inputs(params: Mapping[str, Any]) -> list[str]:
    """The metrics a ratio, derived or cumulative metric reads."""
    found = [_name(params.get("numerator")), _name(params.get("denominator"))]
    found += [_name(m) for m in params.get("metrics") or ()]
    found.append(_name(params.get("metric")))
    return [name for name in found if name]


def mirror(project: Project, build_id: int | None = None) -> list[str]:
    """Make the bound graph mirror the build ``project`` serves, or
    ``build_id``; one report line.

    Writes nothing when no build is served, or when the build's files and
    relations have the digest the graph mirrors already. Runs in the
    caller's binding, a job's or a write of the app, which makes what it
    writes one generation; the vectors of the metrics it changed are
    refreshed once that is accepted. Raises what the client and the graph
    raise.
    """
    build = build_id if build_id is not None else project.serving_build()
    if build is None:
        return ["nothing to mirror: the semantic project serves no build"]
    artifact = project.artifact(build)
    personal = personal_entities(entity_columns(artifact), fetch_pii_feature_columns())
    found = digest(artifact, personal)
    state = semantic_mirror_state()
    if state["digest"] == found:
        return [
            f"build {build} defines what build {state['build_id']} did: the graph "
            "mirrors it already"
        ]
    defined = definitions(artifact, personal)
    with provenance.source(Source.SEMANTIC_LAYER, f"build {build}"):
        written = replace_semantic_mirror(
            build_id=build,
            digest=found,
            semantic_models=defined.semantic_models,
            dimensions=defined.dimensions,
            metrics=defined.metrics,
        )
    refreshed = sorted({*written.changed, *written.removed})
    if refreshed:
        from auto_ontology.vectors import bound

        context.after_commit(lambda: bound.refresh({graph_schema.METRIC: refreshed}))
    return [
        f"mirrored build {build}: {len(defined.metrics)} metrics, "
        f"{len(defined.semantic_models)} semantic models, "
        f"{len(defined.dimensions)} columns with a group-by; "
        f"{len(written.changed)} metrics written, {len(written.removed)} removed"
    ]


#: What the gateway answers while a project has no valid build.
NO_VALID_BUILD = "SEMANTIC_LAYER_NO_VALID_BUILD"
#: The issue of a build with no semantic model, which the backend compiles
#: when a project is created, before its first file is saved.
EMPTY = "EMPTY"


def awaits_first_build(project: Project, error: BaseException) -> bool:
    """Whether ``error`` is the gateway's 409 for a project whose every build
    is the empty one: a project created and not yet given its models.
    ``False`` when the builds cannot be read."""
    if status_of(error) != 409 or getattr(error, "error_code", None) != NO_VALID_BUILD:
        return False
    try:
        builds = [project.build(build.id) for build in project.builds()]
    except Exception:
        logger.debug("Could not read the builds of the semantic project", exc_info=True)
        return False
    return all(
        build.status == "INVALID" and [issue.rule for issue in build.errors] == [EMPTY]
        for build in builds
    )


class SemanticWatch:
    """The app's look at the build the gateway serves, at most once every
    :data:`WATCH_SECONDS`: when it is not the one it saw last, the graph
    mirrors it in one write of ``write``. A project that has only the empty
    build it was created with (:func:`awaits_first_build`) is logged once,
    at info level, and so is a build that appears while a job holds the
    ontology's writer: the compile that published it mirrors it itself, and
    the next look finds it mirrored.

    ``open_project`` gives the system's semantic project, ``None`` before it
    exists; ``write`` binds a write of the app's graph for its block.
    """

    def __init__(
        self,
        open_project: Callable[[], Project | None],
        write: Callable[[], Any],
        *,
        seconds: float = WATCH_SECONDS,
    ) -> None:
        self._open = open_project
        self._write = write
        self._seconds = seconds
        self._seen: int | None = None
        self._project: Project | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._failing = False
        self._awaiting = False

    def check(self) -> list[str]:
        """One look; never raises: a failure is logged and the next look
        tries again."""
        try:
            if self._project is None:
                self._project = self._open()
            if self._project is None:
                return []
            build = self._project.serving_build()
            if build is None or build == self._seen:
                return []
            with self._write():
                report = mirror(self._project, build)
            self._seen = build
        except LeaseHeldError as held:
            logger.info(
                "Semantic layer: build %s waits for the writer: %s", build, held
            )
            return []
        except Exception as error:
            if self._project is not None and awaits_first_build(self._project, error):
                if not self._awaiting:
                    logger.info(
                        "Semantic layer: the semantic project has no valid build "
                        "yet, only the empty one it was created with"
                    )
                self._awaiting = True
                return []
            # Logged once until a look succeeds: the semantic layer may be
            # off, or the project not created yet, for a long time.
            log = logger.debug if self._failing else logger.exception
            log("Could not mirror the served build of the semantic project")
            self._failing = True
            self._project = None
            return []
        self._failing = False
        self._awaiting = False
        for line in report:
            logger.info("Semantic layer: %s", line)
        return report

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name="semantic-watch", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def _run(self) -> None:
        while not self._stop.wait(self._seconds):
            self.check()
