# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The graph mirrors the served build by reference (plan D41): what it
writes from one build's artifact, nothing for an artifact it mirrors
already, and one generation of the app's graph per mirror."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import pytest
import yaml

from auto_ontology.dal import metrics as dal_metrics
from auto_ontology.dal.tests.builders import Ontology
from auto_ontology.hopsworks import semantic_mirror
from auto_ontology.hopsworks.semantic_generate import (
    GENERATED,
    Generated,
    Previous,
    Reserved,
    generate,
)
from auto_ontology.hopsworks.semantic_mirror import SemanticWatch, digest, mirror
from auto_ontology.hopsworks.semantic_project import Project
from auto_ontology.hopsworks.semantic_publish import Clock, publish
from auto_ontology.hopsworks.tests.fakes import STORE
from auto_ontology.hopsworks.tests.semantic_fakes import (
    FakeIssue,
    FakeSemanticLayerError,
    FakeSemanticProject,
    build_graph,
    relations,
    wwi_model,
    wwi_schema,
)
from auto_ontology.store import context, cypher, history
from auto_ontology.store.errors import LeaseHeldError


def make(names: Reserved, previous: Previous) -> Generated:
    return generate(
        wwi_schema(), reserved_names=names, previous=previous, ask=wwi_model()
    )


def _published() -> tuple[FakeSemanticProject, int]:
    fake = FakeSemanticProject("wwi", relations=relations(wwi_schema()))
    published = publish(Project(fake), make, Clock(lambda s: None, lambda: 0.0))
    assert published.build is not None and published.build.id is not None
    return fake, published.build.id


def _semantic_models() -> dict[str, str]:
    return {
        row["name"]: row["model"]
        for row in cypher.read(
            "MATCH (t:Table) WHERE t.semantic_model IS NOT NULL\n"
            "RETURN t.name AS name, t.semantic_model AS model"
        )
    }


def _dimensions() -> dict[tuple[str, str], str]:
    return {
        (row["table"], row["column"]): row["dimension"]
        for row in cypher.read(
            "MATCH (t:Table)-[:CONTAINS]->(c:Column) WHERE c.dimension IS NOT NULL\n"
            "RETURN t.name AS table, c.name AS column, c.dimension AS dimension"
        )
    }


def _metrics() -> dict[str, dict[str, Any]]:
    return {row["name"]: row for row in dal_metrics.fetch_metrics()}


def _model(document: dict[str, Any], name: str) -> dict[str, Any]:
    return next(m for m in document["semantic_models"] if m["name"] == name)


def _ids(columns: dict[tuple[str, str], str], *keys: tuple[str, str]) -> list[str]:
    return sorted(columns[key] for key in keys)


def _table_ids() -> dict[str, str]:
    return {
        row["name"]: row["id"]
        for row in cypher.read("MATCH (t:Table) RETURN t.name AS name, t.id AS id")
    }


def test_the_mirror_writes_what_the_served_build_defines() -> None:
    columns = build_graph(Ontology(), wwi_schema(), STORE)
    fake, build = _published()

    [line] = mirror(Project(fake))

    assert line.startswith(f"mirrored build {build}: ")
    assert _semantic_models() == {
        table.name: table.name for table in wwi_schema().tables
    }
    dimensions = _dimensions()
    assert dimensions[("sales_orders", "status")] == "order__status"
    assert dimensions[("sales_orders", "order_id")] == "order"
    assert dimensions[("sales_order_lines", "order_id")] == "order"
    assert dimensions[("sales_products", "name")] == "product__product_name"
    assert dimensions[("sales_customers", "account_opened")] == (
        "customer__account_opened"
    )
    metrics = _metrics()
    generated = {m["name"] for m in yaml.safe_load(fake.files[GENERATED])["metrics"]}
    assert set(metrics) == generated
    revenue = metrics["revenue"]
    assert (revenue["type"], revenue["origin"], revenue["build_id"]) == (
        "simple",
        "generated",
        build,
    )
    tables = _table_ids()
    assert revenue["reads"] == sorted(
        [
            tables["sales_order_lines"],
            *_ids(
                columns,
                ("sales_order_lines", "quantity"),
                ("sales_order_lines", "unit_price"),
            ),
        ]
    )
    ratio = metrics["revenue_per_order"]
    assert ratio["type"] == "ratio"
    assert set(ratio["reads"]) == set(revenue["reads"]) | {
        tables["sales_orders"],
        columns[("sales_orders", "order_id")],
    }
    [stamp] = cypher.read(
        "MATCH (m:Metric {name: 'revenue'}) RETURN m.src AS src, m.src_ref AS ref"
    )
    assert stamp == {"src": "semantic_layer", "ref": f"build {build}"}
    assert dal_metrics.semantic_mirror_state()["build_id"] == build


def test_a_build_whose_artifact_is_mirrored_already_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build_graph(Ontology(), wwi_schema(), STORE)
    fake, build = _published()
    mirror(Project(fake))
    before = _metrics()
    # A feature group appears elsewhere in the project: a new build id, the
    # same files and relations (spike S2).
    again = fake.compile()
    assert again.id != build and fake.current_build_id == again.id
    assert digest(fake.artifacts[again.id]) == digest(fake.artifacts[build])

    def refuse(**kwargs: Any) -> Any:
        raise AssertionError("the graph was written")

    monkeypatch.setattr(semantic_mirror, "replace_semantic_mirror", refuse)

    assert mirror(Project(fake)) == [
        f"build {again.id} defines what build {build} did: the graph mirrors it already"
    ]
    assert _metrics() == before


def test_a_change_of_the_build_is_written_and_what_left_it_removed() -> None:
    build_graph(Ontology(), wwi_schema(), STORE)
    fake, _ = _published()
    mirror(Project(fake))
    first = _metrics()
    document = yaml.safe_load(fake.files[GENERATED])
    lines = _model(document, "sales_order_lines")
    next(m for m in lines["measures"] if m["name"] == "revenue")["expr"] = (
        "quantity * unit_price * 0.9"
    )
    document["metrics"] = [m for m in document["metrics"] if m["name"] != "units"]
    fake.files[GENERATED] = yaml.safe_dump(document, sort_keys=False)
    fake.files["models/mine.yml"] = (
        "metrics:\n  - name: big_orders\n    label: Big orders\n    type: simple\n"
        "    type_params:\n      measure: order_count\n"
        "    filter: \"{{ Dimension('order__status') }} = 'Delivered'\"\n"
    )
    fake.files["models/drafted/units_sold.yml"] = (
        "metrics:\n  - name: units_sold\n    type: simple\n    type_params:\n"
        "      expr: quantity\n      metric_aggregation_params:\n"
        "        semantic_model: sales_order_lines\n        agg: sum\n"
    )
    build = fake.compile()

    mirror(Project(fake))
    second = _metrics()

    assert second["revenue"]["fingerprint"] != first["revenue"]["fingerprint"]
    assert second["revenue"]["id"] == first["revenue"]["id"]
    assert second["order_count"]["fingerprint"] == first["order_count"]["fingerprint"]
    assert second["order_count"]["build_id"] == build.id
    assert second["big_orders"]["origin"] == "authored"
    drafted = second["units_sold"]
    assert drafted["origin"] == "drafted"
    assert len(drafted["reads"]) == 2
    assert "units" in first and "units" not in second


def test_a_feature_group_that_leaves_the_build_leaves_the_graph() -> None:
    build_graph(Ontology(), wwi_schema(), STORE)
    fake, _ = _published()
    mirror(Project(fake))
    fake.relations = {
        name: relation
        for name, relation in fake.relations.items()
        if name != "sales_crm_accounts"
    }
    document = yaml.safe_load(fake.files[GENERATED])
    document["semantic_models"].remove(_model(document, "sales_crm_accounts"))
    document["metrics"] = [
        m for m in document["metrics"] if m["name"] != "account_count"
    ]
    fake.files[GENERATED] = yaml.safe_dump(document, sort_keys=False)
    fake.compile()

    mirror(Project(fake))

    assert "sales_crm_accounts" not in _semantic_models()
    assert not [key for key in _dimensions() if key[0] == "sales_crm_accounts"]
    assert "account_count" not in _metrics()


def test_the_app_mirrors_a_new_served_build_in_one_generation(app_graph: Any) -> None:
    with app_graph.seed():
        build_graph(Ontology(), wwi_schema(), STORE)
    fake, build = _published()
    store = app_graph.lineage.store
    seeded = history.head(store).generation
    watch = SemanticWatch(
        lambda: Project(fake), lambda: context.writing(app_graph.service), seconds=0
    )

    [line] = watch.check()

    assert line.startswith(f"mirrored build {build}: ")
    assert history.head(store).generation == seeded + 1
    with context.reading(app_graph.service):
        assert "revenue" in _metrics()
    # The same build again is not even looked at; a new build with the same
    # artifact is looked at and writes nothing.
    assert watch.check() == []
    fake.compile()
    assert watch.check()[0].endswith("the graph mirrors it already")
    assert history.head(store).generation == seeded + 1


def test_the_app_tries_again_when_the_project_cannot_be_read() -> None:
    calls: list[str] = []

    def unreachable() -> Project | None:
        calls.append("open")
        raise ConnectionError("no route to the gateway")

    watch = SemanticWatch(unreachable, lambda: None, seconds=0)

    assert watch.check() == [] and watch.check() == []
    assert calls == ["open", "open"]


def _without_a_valid_build(rule: str) -> FakeSemanticProject:
    """A project whose one build is INVALID with ``rule``, which the gateway
    then refuses to serve."""
    fake = FakeSemanticProject(
        check=lambda files: [FakeIssue("ERROR", rule, "found by the compile")]
    )
    fake._build()

    def serving() -> Any:
        raise FakeSemanticLayerError(
            409, "no valid build", error_code="SEMANTIC_LAYER_NO_VALID_BUILD"
        )

    fake.serving = serving  # type: ignore[method-assign]
    return fake


def test_a_new_project_with_only_its_empty_build_is_logged_once_without_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Finding F6: the backend compiles a project when it is created, so its
    first build is INVALID with EMPTY until the models are saved."""
    fake = _without_a_valid_build("EMPTY")
    watch = SemanticWatch(lambda: Project(fake), lambda: None, seconds=0)

    with caplog.at_level(logging.DEBUG, logger="auto_ontology.hopsworks"):
        assert watch.check() == [] and watch.check() == []

    found = [r for r in caplog.records if r.name.endswith("semantic_mirror")]
    assert [(r.levelno, r.exc_info) for r in found] == [(logging.INFO, None)]
    assert "no valid build yet" in found[0].getMessage()


def test_any_other_build_the_gateway_will_not_serve_is_logged_as_a_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = _without_a_valid_build("UNKNOWN_DIMENSION")
    watch = SemanticWatch(lambda: Project(fake), lambda: None, seconds=0)

    with caplog.at_level(logging.INFO, logger="auto_ontology.hopsworks"):
        assert watch.check() == []

    [record] = [r for r in caplog.records if r.name.endswith("semantic_mirror")]
    assert record.levelno == logging.ERROR and record.exc_info is not None


def test_an_entity_over_a_personal_key_gets_no_column_dimension() -> None:
    """Plan D46 revised for keys: the key still joins and counts its own
    table, but nothing downstream takes its entity for a group-by: not the
    primary one, nor a foreign one that points at it."""
    import dataclasses

    from auto_ontology.hopsworks import semantic_generate as g
    from auto_ontology.hopsworks.tests.semantic_fakes import serving_wwi

    base = wwi_schema()
    tagged = g.Schema(
        tuple(
            dataclasses.replace(
                table,
                columns=tuple(
                    dataclasses.replace(
                        column,
                        pii=(table.name, column.name)
                        == ("sales_customers", "customer_id"),
                    )
                    for column in table.columns
                ),
            )
            for table in base.tables
        ),
        base.joins,
    )
    build_graph(Ontology(), tagged, STORE)
    fake = serving_wwi(relations=relations(tagged))

    mirror(Project(fake))

    dimensions = _dimensions()
    assert ("sales_customers", "customer_id") not in dimensions
    assert ("sales_orders", "customer_id") not in dimensions
    assert dimensions[("sales_customers", "category")] == "customer__customer_category"
    assert dimensions[("sales_orders", "order_id")] == "order"
    metrics = _metrics()
    assert "customer_count" in metrics


def test_tagging_a_key_after_a_build_was_mirrored_mirrors_it_again() -> None:
    from auto_ontology.dal.tags import PII_TAG_NAME, TARGET_COLUMN
    from auto_ontology.hopsworks.tests.semantic_fakes import serving_wwi

    columns = build_graph(Ontology(), wwi_schema(), STORE)
    fake = serving_wwi(relations=relations(wwi_schema()))
    mirror(Project(fake))
    assert _dimensions()[("sales_customers", "customer_id")] == "customer"

    ontology = Ontology()
    ontology.label(
        ontology.tag(PII_TAG_NAME),
        TARGET_COLUMN,
        columns[("sales_customers", "customer_id")],
    )
    [line] = mirror(Project(fake))

    assert line.startswith("mirrored build ")
    assert ("sales_customers", "customer_id") not in _dimensions()


def test_a_terms_metrics_and_dimensions_are_those_over_its_tables() -> None:
    """``GET /api/terms/{id}/metrics`` and the Terms list's ``metric_counts``:
    a metric counts for a Term when it reads one of the Term's tables or one
    of their columns, and a dimension is a column of them with a group-by."""
    build_graph(Ontology(), wwi_schema(), STORE)
    fake, _ = _published()
    mirror(Project(fake))
    [lines] = cypher.read(
        "MATCH (t:Table {name: 'sales_order_lines'})-[:REPRESENTS]->(term:Term)\n"
        "RETURN term.id AS id"
    )
    reading = sorted(
        name
        for name, metric in _metrics().items()
        if set(metric["reads"])
        & {
            _table_ids()["sales_order_lines"],
            *(
                row["id"]
                for row in cypher.read(
                    "MATCH (:Table {name: 'sales_order_lines'})-[:CONTAINS]->(c)\n"
                    "RETURN c.id AS id"
                )
            ),
        }
    )

    found = dal_metrics.fetch_term_metrics(lines["id"])

    assert "revenue" in reading
    assert [m["name"] for m in found["metrics"]] == reading
    revenue = next(m for m in found["metrics"] if m["name"] == "revenue")
    assert (revenue["type"], revenue["origin"]) == ("simple", "generated")
    assert {(d["column_name"], d["dimension"]) for d in found["dimensions"]} == {
        (column, dimension)
        for (table, column), dimension in _dimensions().items()
        if table == "sales_order_lines"
    }
    assert {d["table_name"] for d in found["dimensions"]} == {"sales_order_lines"}
    assert dal_metrics.fetch_metric_counts([lines["id"], "no-such-term"]) == [
        {"term_id": lines["id"], "count": len(reading)}
    ]
    assert dal_metrics.fetch_term_metrics("no-such-term") == {
        "metrics": [],
        "dimensions": [],
    }


def test_a_build_published_while_a_job_holds_the_writer_is_logged_without_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The compile that published the build holds the writer until it ends
    and mirrors the build itself; the app's next look finds it mirrored."""
    fake, build = _published()

    @contextmanager
    def held() -> Iterator[None]:
        raise LeaseHeldError("pipeline", "compile#1", datetime(2026, 12, 1), 30.0)
        yield

    watch = SemanticWatch(lambda: Project(fake), held, seconds=0)

    with caplog.at_level(logging.DEBUG, logger="auto_ontology.hopsworks"):
        assert watch.check() == [] and watch.check() == []

    found = [r for r in caplog.records if r.name.endswith("semantic_mirror")]
    assert [(r.levelno, r.exc_info) for r in found] == [(logging.INFO, None)] * 2
    assert f"build {build} waits for the writer" in found[0].getMessage()


def test_what_each_unfiltered_simple_metric_computes_is_read_from_the_artifact() -> (
    None
):
    """A drafted metric is refused when a served one computes it already:
    a generated metric through its measure, a drafted one inline, either
    spelled with other spaces, quotes or case; a filtered one computes
    something else."""
    generated = {
        "semantic_models": [
            {
                "name": "sales_order_lines",
                "measures": [
                    {
                        "name": "line_amount",
                        "agg": "sum",
                        "expr": "quantity * unit_price",
                    },
                    {
                        "name": "order_line_count",
                        "agg": "count_distinct",
                        "expr": "order_line_id",
                    },
                ],
            }
        ],
        "metrics": [
            {
                "name": "total_line_amount",
                "type": "simple",
                "type_params": {"measure": "line_amount"},
            },
            {
                "name": "big_lines",
                "type": "simple",
                "type_params": {"measure": "order_line_count"},
                "filter": "{{ Dimension('order_line__quantity') }} > 10",
            },
        ],
    }
    drafted = {
        "metrics": [
            {
                "name": "delivered_share",
                "type": "simple",
                "type_params": {
                    "expr": "CASE WHEN status = 'Delivered' THEN 1 ELSE 0 END",
                    "metric_aggregation_params": {
                        "semantic_model": "sales_orders",
                        "agg": "average",
                    },
                },
            }
        ]
    }
    artifact = {
        "format": "DBT",
        "files": [
            {"path": "models/generated.yml", "content": yaml.safe_dump(generated)},
            {
                "path": "models/drafted/delivered_share.yml",
                "content": yaml.safe_dump(drafted),
            },
        ],
    }

    computed = semantic_mirror.computed_metrics(artifact)

    assert computed == {
        ("sales_order_lines", "sum", "quantity*unit_price"): "total_line_amount",
        (
            "sales_orders",
            "average",
            "casewhenstatus='delivered'then1else0end",
        ): "delivered_share",
    }
    assert (
        computed[
            semantic_mirror.computation(
                "Sales_Order_Lines", "SUM", '"quantity" *unit_price'
            )
        ]
        == "total_line_amount"
    )
