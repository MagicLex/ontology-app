# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Shared fakes of the semantic layer side (plan D48): the wwi example's
schema as the ontology holds it after compile, a strong model that proposes
the wwi measures, and a semantic project of the ``hopsworks`` client.

:class:`FakeSemanticProject` stores definition files with sha256 ETags,
answers a validation and a compile with what its ``check`` makes of the
files, keeps builds, serves the newest valid build in ``FOLLOW`` and the
promoted one in ``PINNED``, and gives each valid build an artifact.

Its gateway (``list_metrics``, ``group_bys``, ``sql``, ``query`` and
``execute``) reads the served build's dbt files with :class:`FakeCatalog`, a
small model of the layer's names: a semantic model's dimensions under its
primary entity, and those of the models its foreign entities reach, one hop
or two; ``metric_time`` for a measure with an agg time dimension; for a
ratio or derived metric what all its inputs share. It refuses a request that
names something the served build lacks, as the gateway does, and answers
rows from ``rows``. Whether the semantic layer accepts a definition and what
it plans is the business of the loadtests.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from auto_ontology.hopsworks import semantic_generate as g

C = g.SourceColumn


def _table(
    name: str,
    term: str,
    key: str,
    columns: list[g.SourceColumn],
    **more: Any,
) -> g.SourceTable:
    return g.SourceTable(
        name, 1, (C(key, "int"), *columns), primary_key=(key,), term=term, **more
    )


def wwi_schema() -> g.Schema:
    """The seven feature groups of the wwi example (spike S1, ``fgs.json``),
    with the column attributes compile gives them and the semantic foreign
    keys it finds."""
    return g.Schema(
        tables=(
            _table(
                "sales_orders",
                "Sales Order",
                "order_id",
                [
                    C("customer_id", "int"),
                    C("order_date", "date", "Order Date", "When it was ordered."),
                    C("salesperson", "string", "Salesperson"),
                    C("status", "string", "Status", samples=("Delivered",)),
                ],
            ),
            _table(
                "sales_order_lines",
                "Order Line",
                "order_line_id",
                [
                    C("order_id", "int"),
                    C("product_id", "int"),
                    C("quantity", "int", "Quantity"),
                    C("unit_price", "decimal(10,2)", "Unit Price"),
                ],
            ),
            _table(
                "sales_customers",
                "Customer",
                "customer_id",
                [
                    C("name", "string", "Customer Name"),
                    C("category", "string", "Category"),
                    C("city_id", "int"),
                    C("account_opened", "date", "Account Opened"),
                    C("credit_limit", "decimal(10,2)", "Credit Limit"),
                ],
            ),
            _table(
                "sales_cities",
                "City",
                "city_id",
                [
                    C("name", "string", "City Name"),
                    C("state_province_id", "int"),
                    C("population", "int", "Population"),
                ],
            ),
            _table(
                "sales_state_provinces",
                "State Province",
                "state_province_id",
                [
                    C("name", "string", "State Name"),
                    C("code", "string", "Code"),
                    C("country", "string", "Country"),
                    C("sales_territory", "string", "Sales Territory"),
                ],
            ),
            _table(
                "sales_products",
                "Product",
                "product_id",
                [
                    C("name", "string", "Product Name"),
                    C("category", "string", "Category"),
                    C("unit_price", "decimal(10,2)", "Unit Price"),
                    C("stock_on_hand", "int", "Stock On Hand"),
                ],
            ),
            _table(
                "sales_crm_accounts",
                "CRM Account",
                "account_id",
                [
                    C("company_name", "string", "Company Name"),
                    C("country", "string", "Country"),
                    C("account_manager", "string", "Account Manager"),
                ],
            ),
        ),
        joins=(
            g.Join("sales_order_lines", "order_id", "sales_orders", "order_id"),
            g.Join("sales_order_lines", "product_id", "sales_products", "product_id"),
            g.Join("sales_orders", "customer_id", "sales_customers", "customer_id"),
            g.Join("sales_customers", "city_id", "sales_cities", "city_id"),
            g.Join(
                "sales_cities",
                "state_province_id",
                "sales_state_provinces",
                "state_province_id",
            ),
        ),
    )


@dataclass
class FakeModel:
    """The strong model: a :class:`~auto_ontology.hopsworks.semantic_generate.TableProposal`
    per table by name, and one reply for the ratio and derived metrics."""

    tables: dict[str, g.TableProposal] = field(default_factory=dict)
    metrics: g.MetricProposals | None = None
    asked: list[str] = field(default_factory=list)

    def __call__(self, messages: list[Any], schema: type[Any]) -> Any:
        text = str(messages[-1].content)
        if schema is g.MetricProposals:
            self.asked.append("metrics")
            return self.metrics or g.MetricProposals(metrics=[])
        table = text.splitlines()[0].removeprefix("Table: ")
        self.asked.append(table)
        return self.tables.get(table) or g.TableProposal(
            measures=[], time=None, time_reason=None
        )


def measure(name: str, agg: str, expr: str, label: str = "") -> g.ProposedMeasure:
    return g.ProposedMeasure(
        name=name,
        label=label or name.replace("_", " ").capitalize(),
        description=f"The {agg} of {expr}.",
        agg=agg,
        expr=expr,
    )


def wwi_model() -> FakeModel:
    """What the strong model proposes for wwi: revenue and units on the
    order lines, and revenue per order across them."""
    return FakeModel(
        tables={
            "sales_order_lines": g.TableProposal(
                measures=[
                    measure("revenue", "sum", "quantity * unit_price", "Revenue"),
                    measure("units", "sum", "quantity", "Units"),
                ],
                time=None,
                time_reason=None,
            )
        },
        metrics=g.MetricProposals(
            metrics=[
                g.ProposedMetric(
                    name="revenue_per_order",
                    label="Revenue per order",
                    description="Revenue over orders, the basket size.",
                    kind="ratio",
                    numerator="revenue",
                    denominator="order_count",
                    expr=None,
                    metrics=[],
                )
            ]
        ),
    )


def build_graph(
    ontology: Any,
    schema: g.Schema,
    store: str,
    pii: Collection[tuple[str, str]] = (),
) -> dict[tuple[str, str], str]:
    """``schema`` in the bound graph as ingest and compile leave it, each
    table the feature group of id its position in ``schema`` and the
    ``(table, column)`` of ``pii`` tagged PII; the column ids by table and
    column."""
    from auto_ontology.dal.tags import PII_TAG_NAME, TARGET_COLUMN

    database = ontology.database(store)
    source = ontology.schema(database, "sales_mysql")
    columns: dict[tuple[str, str], str] = {}
    attributes: dict[tuple[str, str], str] = {}
    tag = None
    for position, table in enumerate(schema.tables, start=1):
        table_id = ontology.table(
            source,
            table.name,
            pk=list(table.primary_key),
            feature_group=table.name,
            feature_group_version=table.version,
            feature_group_id=position,
            feature_store=table.feature_store or store,
        )
        term = ontology.term(table.term or table.name, represents=[table_id])
        for ordinal, column in enumerate(table.columns, start=1):
            column_id = ontology.column(
                table_id,
                column.name,
                data_type=column.data_type,
                ordinal_position=ordinal,
                sample_values=json.dumps(list(column.samples))
                if column.samples
                else None,
            )
            columns[(table.name, column.name)] = column_id
            attributes[(table.name, column.name)] = ontology.attribute(
                column.label or f"{column.name} key",
                term_id=term,
                column_id=column_id,
                description=column.description,
            )
            if (table.name, column.name) in pii:
                tag = tag or ontology.tag(PII_TAG_NAME)
                ontology.label(tag, TARGET_COLUMN, column_id)
    for join in schema.joins:
        ontology.semantic_fk(
            columns[(join.table, join.column)],
            attributes[(join.target, join.target_column)],
        )
    return columns


# ---------------------------------------------------------------------------
# A semantic project of the hopsworks client
# ---------------------------------------------------------------------------


class FakeSemanticLayerError(Exception):
    """What the client raises for a refused request, with its status and the
    gateway's code."""

    def __init__(
        self, status_code: int, message: str = "", error_code: str | None = None
    ) -> None:
        super().__init__(message or f"HTTP {status_code}")
        self.status_code = status_code
        self.error_code = error_code


class FakeBuildException(Exception):
    """The client's ``SemanticBuildException``: an INVALID or FAILED build."""

    def __init__(self, build: FakeBuild) -> None:
        super().__init__(f"build {build.id} is {build.status}")
        self.build = build
        self.issues = list(build.issues or [])


@dataclass
class FakeIssue:
    level: str
    rule: str
    message: str
    file: str | None = None
    element: str | None = None
    line: int | None = None
    column: int | None = None


@dataclass
class FakeBuild:
    id: int | None
    status: str
    issues: list[FakeIssue] | None = None
    error_count: int = 0
    warning_count: int = 0


@dataclass
class FakeFile:
    path: str
    etag: str | None = None
    content: str | None = None
    size: int | None = None


@dataclass
class FakeServing:
    build_id: int | None
    stale: bool = False


def etag_of(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


#: ``files -> issues``: what the fake layer finds in a project's files.
Check = Callable[[Mapping[str, str]], list[FakeIssue]]


def no_issues(files: Mapping[str, str]) -> list[FakeIssue]:
    return []


class FakeSemanticProject:
    """A semantic project, with the calls of HWORKS-3965 (``validate`` with
    files, the file calls, ``get_artifact``, ``execute``) unless ``legacy``,
    which leaves them out as a client from before them does."""

    def __init__(
        self,
        name: str = "wwi",
        *,
        check: Check = no_issues,
        mode: str = "FOLLOW",
        files: Mapping[str, str] | None = None,
        relations: Mapping[str, Mapping[str, Any]] | None = None,
        legacy: bool = False,
    ) -> None:
        self.id = 7
        self.project_id = 119
        self.name = name
        self.root_path = f"/Projects/p/Resources/ontology/{name}/semantic"
        self.deployment_mode = mode
        self.check = check
        self.files: dict[str, str] = dict(files or {})
        self.relations = dict(relations or {})
        self.builds: list[FakeBuild] = []
        self.artifacts: dict[int, dict[str, Any]] = {}
        self.current_build_id: int | None = None
        self.calls: list[tuple[Any, ...]] = []
        #: Hooks a test sets to change what the next call sees.
        self.before_save: Callable[[str], None] | None = None
        self.before_compile: Callable[[], None] | None = None
        self.compile_error: Exception | None = None
        self.failing_metrics: dict[str, str] = {}
        self.served_after: int = 0
        #: ``request -> rows`` of a query, the request as ``execute`` takes it.
        self.rows: Callable[[Mapping[str, Any]], list[dict[str, Any]]] = _one_row
        #: Refusals of the next ``sql`` calls, one message each, oldest first.
        self.sql_refusals: list[str] = []
        #: What ``execute`` says of a run beyond its rows.
        self.answered: dict[str, Any] = {"cache": "miss", "served_from": None}
        self._next_build = 100
        if legacy:
            for call in (
                "validate",
                "list_files",
                "read_file",
                "save_file",
                "delete_file",
                "get_artifact",
                "execute",
            ):
                setattr(self, call, None)

    # -- files --------------------------------------------------------------

    def list_files(self) -> list[FakeFile]:
        self.calls.append(("list_files",))
        return [
            FakeFile(path, etag_of(text), size=len(text.encode()))
            for path, text in sorted(self.files.items())
        ]

    def read_file(self, path: str) -> FakeFile:
        self.calls.append(("read_file", path))
        if path not in self.files:
            raise FakeSemanticLayerError(404, f"no file {path}")
        text = self.files[path]
        return FakeFile(path, etag_of(text), text, len(text.encode()))

    def save_file(self, path: str, content: str, etag: str | None = None) -> FakeFile:
        self.calls.append(("save_file", path, etag))
        if self.before_save is not None:
            hook, self.before_save = self.before_save, None
            hook(path)
        stored = self.files.get(path)
        if etag is None and stored is not None:
            raise FakeSemanticLayerError(412, f"{path} exists")
        if (
            etag is not None
            and etag != "*"
            and (stored is None or etag_of(stored) != etag)
        ):
            raise FakeSemanticLayerError(412, f"{path} changed")
        self.files[path] = content
        return FakeFile(path, etag_of(content), content, len(content.encode()))

    def delete_file(self, path: str, etag: str) -> None:
        self.calls.append(("delete_file", path, etag))
        stored = self.files.get(path)
        if stored is None or (etag != "*" and etag_of(stored) != etag):
            raise FakeSemanticLayerError(412, f"{path} changed")
        del self.files[path]

    def validate(self, files: Mapping[str, str | None] | None = None) -> FakeBuild:
        self.calls.append(("validate", sorted((files or {}).items())))
        laid = dict(self.files)
        for path, text in (files or {}).items():
            if text is None:
                laid.pop(path, None)
            else:
                laid[path] = text
        issues = self.check(laid)
        errors = sum(issue.level == "ERROR" for issue in issues)
        return FakeBuild(
            None,
            "INVALID" if errors else "VALID",
            issues,
            errors,
            len(issues) - errors,
        )

    # -- builds -------------------------------------------------------------

    def compile(self, wait: bool = True) -> FakeBuild:
        self.calls.append(("compile",))
        if self.before_compile is not None:
            hook, self.before_compile = self.before_compile, None
            hook()
        build = self._build()
        if self.compile_error is not None:
            error, self.compile_error = self.compile_error, None
            raise error
        if build.status != "VALID":
            raise FakeBuildException(build)
        return build

    def _build(self) -> FakeBuild:
        issues = self.check(self.files)
        errors = sum(issue.level == "ERROR" for issue in issues)
        build = FakeBuild(
            self._next_build, "INVALID" if errors else "VALID", issues, errors
        )
        self._next_build += 1
        self.builds.append(build)
        if build.status == "VALID":
            self.artifacts[build.id] = {
                "formatVersion": 2,
                "format": "DBT",
                "files": [
                    {"path": path, "content": text}
                    for path, text in sorted(self.files.items())
                ],
                "relations": dict(self.relations),
                "timeSpines": {},
                "issues": [],
            }
            if self.deployment_mode == "FOLLOW":
                self.current_build_id = build.id
        return build

    def get_builds(self) -> list[FakeBuild]:
        self.calls.append(("get_builds",))
        return [
            FakeBuild(b.id, b.status, None, b.error_count, b.warning_count)
            for b in reversed(self.builds)
        ]

    def get_build(self, build_id: int) -> FakeBuild:
        return next(b for b in self.builds if b.id == build_id)

    def promote(self, build_id: int) -> FakeSemanticProject:
        self.calls.append(("promote", build_id))
        self.current_build_id = build_id
        return self

    def get_artifact(self, build_id: int | None = None) -> dict[str, Any]:
        self.calls.append(("get_artifact", build_id))
        found = build_id if build_id is not None else self.current_build_id
        if found not in self.artifacts:
            raise FakeSemanticLayerError(404, f"no artifact of build {found}")
        return self.artifacts[found]

    # -- the gateway --------------------------------------------------------

    def serving(self) -> FakeServing:
        self.calls.append(("serving",))
        if self.served_after > 0:
            self.served_after -= 1
            older = [b.id for b in self.builds if b.status == "VALID"][:-1]
            return FakeServing(older[-1] if older else None)
        return FakeServing(self.current_build_id)

    def query(self, **request: Any) -> list[dict[str, Any]]:
        self.calls.append(("query", request))
        for metric in request.get("metrics") or ():
            if metric in self.failing_metrics:
                raise FakeSemanticLayerError(502, self.failing_metrics[metric])
        return [{metric: 1 for metric in request.get("metrics") or ()}]

    def served_files(self) -> dict[str, str]:
        """The files of the build the gateway serves. Raises 409, as the
        gateway does, while no build is served."""
        artifact = self.artifacts.get(self.current_build_id or -1)
        if artifact is None:
            raise FakeSemanticLayerError(409, "SEMANTIC_LAYER_NO_VALID_BUILD")
        return {f["path"]: f["content"] for f in artifact["files"]}

    def catalog(self) -> FakeCatalog:
        return FakeCatalog(self.served_files())

    def list_metrics(self) -> list[FakeMetric]:
        self.calls.append(("list_metrics",))
        return self.catalog().metrics()

    def group_bys(self, metrics: list[str] | None = None) -> list[FakeGroupBy]:
        self.calls.append(("group_bys", list(metrics or ())))
        return self.catalog().group_bys(metrics)

    def sql(self, **request: Any) -> str:
        self.calls.append(("sql", request))
        if self.sql_refusals:
            raise FakeSemanticLayerError(400, self.sql_refusals.pop(0))
        refused = self.catalog().refuses(request)
        if refused is not None:
            raise FakeSemanticLayerError(400, refused)
        return plan_text(request)

    def execute(self, **request: Any) -> FakeQueryResult:
        self.calls.append(("execute", request))
        refused = self.catalog().refuses(request)
        if refused is not None:
            raise FakeSemanticLayerError(400, refused)
        for metric in request.get("metrics") or ():
            if metric in self.failing_metrics:
                raise FakeSemanticLayerError(502, self.failing_metrics[metric])
        wanted = {k: v for k, v in request.items() if k != "dataframe_type"}
        return FakeQueryResult(
            rows=self.rows(wanted),
            sql=plan_text(wanted),
            build_id=self.current_build_id,
            stale=False,
            truncated=False,
            **self.answered,
        )

    def serve(self, files: Mapping[str, str]) -> int:
        """Store ``files`` and compile them; the build's id, served in
        ``FOLLOW``."""
        self.files.update(files)
        build = self._build()
        assert build.id is not None and build.status == "VALID", build
        return build.id


def parsed(text: str) -> dict[str, Any]:
    return yaml.safe_load(text) or {}


def plan_text(request: Mapping[str, Any]) -> str:
    """The SQL the fake gateway plans: the request it was given, readable
    back by a test."""
    shown = {k: v for k, v in sorted(request.items()) if v not in (None, [], {})}
    return f"SELECT /* fake plan */ {json.dumps(shown, sort_keys=True, default=str)}"


def _one_row(request: Mapping[str, Any]) -> list[dict[str, Any]]:
    names = [*(request.get("group_by") or ()), *(request.get("metrics") or ())]
    return [{name: 1 for name in names}]


# ---------------------------------------------------------------------------
# The gateway's view of a dbt project
# ---------------------------------------------------------------------------

#: The fixture of the generated wwi project the chat tests serve.
WWI_GENERATED = Path(__file__).with_name("fixtures") / "wwi_generated.yml"
_TIME_GRAINS = ("day", "week", "month", "quarter", "year")
_TEMPLATE_NAME = re.compile(r"(?:Dimension|TimeDimension|Entity)\(\s*'([^']+)'")


def wwi_generated() -> str:
    return WWI_GENERATED.read_text(encoding="utf-8")


@dataclass
class FakeMetric:
    name: str
    label: str | None = None
    description: str | None = None
    type: str | None = None


@dataclass
class FakeGroupBy:
    name: str
    type: str
    label: str | None = None
    description: str | None = None
    queryable_granularities: list[str] = field(default_factory=list)


@dataclass
class FakeQueryResult:
    rows: Any = None
    sql: str | None = None
    build_id: int | None = None
    stale: bool | None = None
    truncated: bool | None = None
    cache: str | None = None
    served_from: str | None = None


class FakeCatalog:
    """The names a build of ``files``, dbt YAML under ``models/``, offers."""

    def __init__(self, files: Mapping[str, str]) -> None:
        self.models: dict[str, Mapping[str, Any]] = {}
        self.metric_defs: dict[str, Mapping[str, Any]] = {}
        for path, text in sorted(files.items()):
            if not path.startswith("models/"):
                continue
            for document in yaml.safe_load_all(text):
                if not isinstance(document, Mapping):
                    continue
                for model in document.get("semantic_models") or ():
                    self.models[str(model["name"])] = model
                for metric in document.get("metrics") or ():
                    self.metric_defs[str(metric["name"])] = metric
        self.measures = {
            str(measure["name"]): (name, measure)
            for name, model in self.models.items()
            for measure in model.get("measures") or ()
        }

    def metrics(self) -> list[FakeMetric]:
        return [
            FakeMetric(
                name,
                metric.get("label"),
                metric.get("description"),
                str(metric.get("type") or "simple").upper(),
            )
            for name, metric in self.metric_defs.items()
        ]

    # -- models -------------------------------------------------------------

    @staticmethod
    def _entities(model: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        return list(model.get("entities") or ())

    def _primary(self, model: Mapping[str, Any]) -> str | None:
        for entity in self._entities(model):
            if entity.get("type") == "primary":
                return str(entity["name"])
        found = model.get("primary_entity")
        return str(found) if found else None

    def _owner(self, entity: str) -> Mapping[str, Any] | None:
        for model in self.models.values():
            if any(
                e.get("name") == entity and e.get("type") in ("primary", "unique")
                for e in self._entities(model)
            ):
                return model
        return None

    @staticmethod
    def _dimension(prefix: str, dimension: Mapping[str, Any]) -> FakeGroupBy:
        time = dimension.get("type") == "time"
        return FakeGroupBy(
            f"{prefix}__{dimension['name']}",
            "TIME" if time else "CATEGORICAL",
            dimension.get("label"),
            dimension.get("description"),
            list(_TIME_GRAINS) if time else [],
        )

    def _reached(self, model: Mapping[str, Any]) -> list[FakeGroupBy]:
        found: list[FakeGroupBy] = []
        primary = self._primary(model)
        if primary is not None:
            found += [
                self._dimension(primary, d) for d in model.get("dimensions") or ()
            ]
        for entity in self._entities(model):
            found.append(FakeGroupBy(str(entity["name"]), "ENTITY"))
            if entity.get("type") != "foreign":
                continue
            target = self._owner(str(entity["name"]))
            if target is None:
                continue
            found += [
                self._dimension(str(entity["name"]), d)
                for d in target.get("dimensions") or ()
            ]
            for second in self._entities(target):
                if second.get("type") != "foreign":
                    continue
                path = f"{entity['name']}__{second['name']}"
                found.append(FakeGroupBy(path, "ENTITY"))
                further = self._owner(str(second["name"]))
                if further is not None:
                    found += [
                        self._dimension(path, d)
                        for d in further.get("dimensions") or ()
                    ]
        return found

    # -- metrics ------------------------------------------------------------

    def _measure_models(self, metric: str, seen: frozenset[str] = frozenset()) -> list:
        """``(model, has time)`` of each measure ``metric`` reads."""
        definition = self.metric_defs.get(metric)
        if definition is None or metric in seen:
            return []
        params = definition.get("type_params") or {}
        found = []
        if params.get("measure"):
            model_name, measure = self.measures[str(params["measure"])]
            model = self.models[model_name]
            timed = measure.get("agg_time_dimension") or (
                model.get("defaults") or {}
            ).get("agg_time_dimension")
            found.append((model, bool(timed)))
        aggregation = params.get("metric_aggregation_params") or {}
        if aggregation.get("semantic_model"):
            model = self.models[str(aggregation["semantic_model"])]
            timed = aggregation.get("agg_time_dimension") or (
                model.get("defaults") or {}
            ).get("agg_time_dimension")
            found.append((model, bool(timed)))
        inputs = [params.get("numerator"), params.get("denominator")]
        inputs += [
            m.get("name") if isinstance(m, Mapping) else m
            for m in params.get("metrics") or ()
        ]
        for name in inputs:
            if name:
                found += self._measure_models(str(name), seen | {metric})
        return found

    def group_bys(self, metrics: list[str] | None) -> list[FakeGroupBy]:
        if not metrics:
            union: dict[str, FakeGroupBy] = {}
            for model in self.models.values():
                for group_by in self._reached(model):
                    union.setdefault(group_by.name, group_by)
            return list(union.values())
        shared: dict[str, FakeGroupBy] | None = None
        for metric in metrics:
            if metric not in self.metric_defs:
                raise FakeSemanticLayerError(400, f"unknown metric '{metric}'")
            own: dict[str, FakeGroupBy] = {}
            sources = self._measure_models(metric)
            for position, (model, _) in enumerate(sources):
                reached = {g.name: g for g in self._reached(model)}
                own = (
                    reached
                    if position == 0
                    else {k: v for k, v in own.items() if k in reached}
                )
            if sources and all(timed for _, timed in sources):
                own["metric_time"] = FakeGroupBy(
                    "metric_time", "TIME", None, None, list(_TIME_GRAINS)
                )
            shared = (
                own if shared is None else {k: v for k, v in shared.items() if k in own}
            )
        return list((shared or {}).values())

    def refuses(self, request: Mapping[str, Any]) -> str | None:
        """Why the gateway refuses ``request``, as the client takes it, or
        ``None``."""
        metrics = list(request.get("metrics") or ())
        for metric in metrics:
            if metric not in self.metric_defs:
                return f"unknown metric '{metric}'"
        offered = self.group_bys(metrics or None)
        names = [*(request.get("group_by") or ())]
        names += [f["group_by"] for f in request.get("filters") or ()]
        names += [
            name.lstrip("-")
            for name in request.get("order_by") or ()
            if name.lstrip("-") not in metrics
        ]
        for text in request.get("where") or ():
            names += _TEMPLATE_NAME.findall(text)
        for name in names:
            if not any(_accepts(group_by, name) for group_by in offered):
                scope = ", ".join(metrics) or "a query without metrics"
                return f"'{name}' is not available for {scope}"
        if request.get("time_range") and not any(
            g.name == "metric_time" for g in offered
        ):
            return f"{', '.join(metrics) or 'a query without metrics'} has no time"
        if request.get("apply_group_by") is False and metrics:
            return "apply_group_by=False lists the rows of a query without metrics"
        return None


def _accepts(group_by: FakeGroupBy, name: str) -> bool:
    if name == group_by.name:
        return True
    base, _, last = name.rpartition("__")
    return (
        base == group_by.name
        and group_by.type == "TIME"
        and (last in group_by.queryable_granularities or last.startswith("extract_"))
    )


def serving_wwi(**options: Any) -> FakeSemanticProject:
    """A project that serves the generated wwi project."""
    project = FakeSemanticProject("sales_ontology_p3", **options)
    project.serve({"models/generated.yml": wwi_generated()})
    return project


def relations(schema: g.Schema) -> dict[str, dict[str, Any]]:
    """The artifact's relations of the models the generator makes of
    ``schema``, with the feature group ids :func:`build_graph` gives."""
    return {
        g.element_name(table.name): {
            "catalog": "delta",
            "schema": "ontmount_featurestore",
            "table": f"{table.name}_{table.version}",
            "columns": {c.name: c.data_type for c in table.columns},
            "featureGroupId": position,
            "eventTime": table.event_time,
        }
        for position, table in enumerate(schema.tables, start=1)
    }
