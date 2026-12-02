# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The generated semantic project (plan D40): the wwi example against the
project written by hand that answered its questions, and the rules for
personal data, column types and names."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from auto_ontology.hopsworks import semantic_generate as g
from auto_ontology.hopsworks.semantic_bridge import Suggestion, saved_query
from auto_ontology.hopsworks.tests.semantic_fakes import (
    FakeModel,
    build_graph,
    measure,
    wwi_model,
    wwi_schema,
)

REFERENCE = Path(__file__).parent / "fixtures" / "wwi_semantic.yml"
C = g.SourceColumn


def _by_feature_group(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The semantic models by the feature group they read: ``ref('x')``."""
    return {
        model["model"].removeprefix("ref('").removesuffix("')"): model
        for model in document.get("semantic_models") or []
    }


def _elements(model: dict[str, Any], kind: str) -> set[tuple[str, str, str]]:
    """``(name, type, column)`` of each entity or dimension; an element
    without ``expr`` reads the column of its name."""
    return {
        (e["name"], e.get("type", "foreign"), str(e.get("expr", e["name"])))
        for e in model.get(kind) or []
    }


def _measures(model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["name"]: m for m in model.get("measures") or []}


def _document(generated: g.Generated) -> dict[str, Any]:
    return yaml.safe_load(generated.render())


@pytest.fixture
def wwi() -> dict[str, Any]:
    return _document(g.generate(wwi_schema(), ask=wwi_model()))


def test_the_wwi_schema_gives_the_project_written_by_hand(wwi: dict[str, Any]) -> None:
    reference = _by_feature_group(yaml.safe_load(REFERENCE.read_text()))
    generated = _by_feature_group(wwi)

    # The hand-written file left out the CRM accounts, which join nothing.
    assert set(generated) == set(reference) | {"sales_crm_accounts"}
    for group, written in reference.items():
        model = generated[group]
        assert model["config"]["meta"]["hopsworks"] == {
            "feature_group": group,
            "version": 1,
        }
        assert _elements(model, "entities") == _elements(written, "entities"), group
        dimensions = _elements(model, "dimensions")
        expected = _elements(written, "dimensions") - {
            # The constant date the order lines needed before HWORKS-3965.
            ("no_date", "time", "DATE '1970-01-01'")
        }
        assert expected <= dimensions, group
        # Numeric columns are dimensions too (plan D40, fact 2), and the code
        # of a state the hand-written file left out.
        assert (
            dimensions - expected
            == {
                "sales_orders": set(),
                "sales_order_lines": {
                    ("quantity", "categorical", "quantity"),
                    ("unit_price", "categorical", "unit_price"),
                },
                "sales_customers": {("credit_limit", "categorical", "credit_limit")},
                "sales_cities": {("population", "categorical", "population")},
                "sales_state_provinces": {("code", "categorical", "code")},
                "sales_products": {("unit_price", "categorical", "unit_price")},
            }[group]
        ), group
        for name, written_measure in _measures(written).items():
            found = _measures(model)[name]
            assert (found["agg"], found["expr"]) == (
                written_measure["agg"],
                written_measure["expr"],
            ), name

    lines = generated["sales_order_lines"]
    assert "defaults" not in lines
    assert _measures(lines)["revenue"]["agg_time_dimension"] == "order__order_date"
    assert _measures(lines)["units"]["agg_time_dimension"] == "order__order_date"
    assert generated["sales_orders"]["defaults"] == {"agg_time_dimension": "order_date"}
    assert generated["sales_customers"]["defaults"] == {
        "agg_time_dimension": "account_opened"
    }
    products = generated["sales_products"]
    assert "defaults" not in products
    assert _measures(products) == {
        "product_count": {
            "name": "product_count",
            "label": "Product count",
            "description": "The number of distinct product_id values of sales_products.",
            "agg": "count_distinct",
            "expr": "product_id",
        }
    }
    # Every table with a key counts its keys; nothing else is summed but what
    # the model proposed.
    assert {group: sorted(_measures(model)) for group, model in generated.items()} == {
        "sales_cities": ["city_count"],
        "sales_crm_accounts": ["account_count"],
        "sales_customers": ["customer_count"],
        "sales_order_lines": ["order_line_count", "revenue", "units"],
        "sales_orders": ["order_count"],
        "sales_products": ["product_count"],
        "sales_state_provinces": ["state_province_count"],
    }
    metrics = {m["name"]: m for m in wwi["metrics"]}
    assert metrics["revenue"]["type_params"] == {"measure": "revenue"}
    assert metrics["revenue_per_order"] == {
        "name": "revenue_per_order",
        "label": "Revenue per order",
        "description": "Revenue over orders, the basket size.",
        "type": "ratio",
        "type_params": {"numerator": "revenue", "denominator": "order_count"},
    }
    labels = [m.get("label") for m in wwi["metrics"]]
    assert len(labels) == len(set(labels))


def test_the_five_questions_name_what_the_generated_project_defines(
    wwi: dict[str, Any],
) -> None:
    """The group-bys and filters spike S1 asked the five questions with."""
    models = _by_feature_group(wwi)
    qualified = {
        f"{model_primary(model)}__{d['name']}"
        for model in models.values()
        for d in model.get("dimensions") or []
    }
    assert {
        "order__status",
        "order__salesperson",
        "state_province__state_name",
        "product__product_name",
        "product__stock_on_hand",
    } <= qualified
    assert {"revenue", "order_count", "customer_count"} <= {
        m["name"] for m in wwi["metrics"]
    }
    # customer -> city -> state_province: the two hops of the state question.
    assert ("city", "foreign", "city_id") in _elements(
        models["sales_customers"], "entities"
    )
    assert ("state_province", "foreign", "state_province_id") in _elements(
        models["sales_cities"], "entities"
    )


def model_primary(model: dict[str, Any]) -> str:
    return next(
        (e["name"] for e in model.get("entities") or [] if e["type"] == "primary"),
        model.get("primary_entity", ""),
    )


def _with(table: str, schema: g.Schema, **changes: Any) -> g.Schema:
    return replace(
        schema,
        tables=tuple(
            replace(t, **changes) if t.name == table else t for t in schema.tables
        ),
    )


def _tagged(schema: g.Schema, table: str, *columns: str) -> g.Schema:
    found = next(t for t in schema.tables if t.name == table)
    return _with(
        table,
        schema,
        columns=tuple(
            replace(c, pii=True) if c.name in columns else c for c in found.columns
        ),
    )


def test_a_column_tagged_pii_is_no_dimension_and_in_no_measure_but_a_key_joins() -> (
    None
):
    """Plan D46, with its keys: a key tagged PII stays an entity and keeps
    its distinct count; nothing else reads a column tagged PII."""
    schema = _tagged(wwi_schema(), "sales_customers", "name", "city_id")
    schema = _tagged(schema, "sales_orders", "order_date")
    schema = _tagged(schema, "sales_products", "product_id")
    model = wwi_model()
    model.tables["sales_customers"] = g.TableProposal(
        measures=[
            measure("credit", "sum", "credit_limit"),
            measure("named", "count_distinct", "name"),
            measure("cities", "count_distinct", "city_id"),
        ],
        time=None,
        time_reason=None,
    )
    model.tables["sales_products"] = g.TableProposal(
        measures=[measure("products", "count", "product_id")],
        time=None,
        time_reason=None,
    )

    generated = g.generate(schema, ask=model)
    text = generated.render()
    models = _by_feature_group(yaml.safe_load(text))

    customers = models["sales_customers"]
    assert {"name", "city_id"}.isdisjoint(
        e[2] for e in _elements(customers, "dimensions")
    )
    assert ("city", "foreign", "city_id") in _elements(customers, "entities")
    assert sorted(_measures(customers)) == ["credit", "customer_count"]
    report = "\n".join(generated.report)
    assert "measure sales_customers.named left out: 'name' reads name" in report
    assert "measure sales_customers.cities left out: 'city_id' reads city_id" in report
    # No time over the orders' date, so the order lines' measures have none.
    assert "order_date" not in {
        e[2] for e in _elements(models["sales_orders"], "dimensions")
    }
    lines = _measures(models["sales_order_lines"])
    assert all("agg_time_dimension" not in m for m in lines.values())
    # A primary key tagged PII is the product entity still, counted only by
    # its distinct count, and the order lines join to it through their
    # reference to it, which holds its values and is no dimension either.
    products = models["sales_products"]
    assert ("product", "primary", "product_id") in _elements(products, "entities")
    assert "primary_entity" not in products
    assert sorted(_measures(products)) == ["product_count"]
    assert "measure sales_products.products left out: 'product_id' reads" in report
    order_lines = models["sales_order_lines"]
    assert ("product", "foreign", "product_id") in _elements(order_lines, "entities")
    assert "product_id" not in {
        e[2] for model in models.values() for e in _elements(model, "dimensions")
    }


def test_a_customer_key_tagged_pii_still_counts_customers_by_state() -> None:
    """With the customers' key tagged PII, customer_count still reaches the
    state's name through the city and the state province."""
    schema = _tagged(wwi_schema(), "sales_customers", "customer_id", "name")

    generated = g.generate(schema, ask=wwi_model())
    models = _by_feature_group(_document(generated))

    customers = models["sales_customers"]
    assert ("customer", "primary", "customer_id") in _elements(customers, "entities")
    assert ("city", "foreign", "city_id") in _elements(customers, "entities")
    assert _measures(customers)["customer_count"]["agg"] == "count_distinct"
    assert ("customer", "foreign", "customer_id") in _elements(
        models["sales_orders"], "entities"
    )
    assert ("state_province", "foreign", "state_province_id") in _elements(
        models["sales_cities"], "entities"
    )
    assert ("state_name", "categorical", "name") in _elements(
        models["sales_state_provinces"], "dimensions"
    )
    assert "customer_count" in {m.name for m in generated.metrics}
    assert "customer_id" not in {
        e[2] for model in models.values() for e in _elements(model, "dimensions")
    }


def test_no_saved_query_groups_or_filters_by_a_key_tagged_pii() -> None:
    schema = _tagged(wwi_schema(), "sales_customers", "customer_id")

    def asked(name: str, group_by: tuple[str, ...], where: tuple[str, ...]) -> Any:
        return saved_query(
            Suggestion(
                name=name,
                question=f"{name}?",
                why="",
                metrics=("order_count",),
                group_by=group_by,
                where=where,
            )
        )

    generated = g.generate(
        schema,
        saved_queries=[
            asked("by_customer", ("customer",), ()),
            asked("one_customer", (), ("{{ Entity('order__customer') }} = 7",)),
            asked("by_state", ("customer__city__state_province__state_name",), ()),
        ],
    )

    assert [q["name"] for q in generated.saved_queries] == ["by_state"]
    assert (
        "saved query one_customer left out: it groups or filters by customer, "
        "whose key is tagged PII" in generated.report
    )


def test_a_proposal_that_reads_as_a_measure_or_metric_made_before_is_left_out() -> None:
    """Finding F10: the model proposed a count of order_id beside the
    distinct count of the key, which holds each order once."""
    model = wwi_model()
    model.tables["sales_orders"] = g.TableProposal(
        measures=[
            measure("order_count", "count", "order_id"),
            measure("orders", "count_distinct", "(sales_orders.order_id)"),
        ],
        time=None,
        time_reason=None,
    )
    lines = model.tables["sales_order_lines"]
    lines.measures.append(measure("line_amount", "sum", "(quantity*unit_price)"))
    assert model.metrics is not None
    model.metrics.metrics.append(
        model.metrics.metrics[0].model_copy(update={"name": "basket_size"})
    )

    generated = g.generate(wwi_schema(), ask=model)
    models = _by_feature_group(_document(generated))

    assert sorted(_measures(models["sales_orders"])) == ["order_count"]
    assert sorted(_measures(models["sales_order_lines"])) == [
        "order_line_count",
        "revenue",
        "units",
    ]
    assert [m.name for m in generated.metrics if m.type == "ratio"] == [
        "revenue_per_order"
    ]
    for line in (
        "measure sales_orders.orders left out: it reads as order_count does",
        "measure sales_order_lines.line_amount left out: it reads as revenue does",
        "metric basket_size left out: it reads as revenue_per_order does",
    ):
        assert line in generated.report
    # A count of a key that a feature group with an event time may hold on
    # several rows counts rows.
    timed = _with("sales_orders", wwi_schema(), event_time="order_date")
    generated = g.generate(timed, ask=model)
    assert sorted(
        _measures(_by_feature_group(_document(generated))["sales_orders"])
    ) == [
        "order_count",
        "sales_orders_order_count",
    ]


def test_a_feature_group_whose_event_time_is_tagged_pii_has_no_semantic_model() -> None:
    schema = _with("sales_orders", wwi_schema(), event_time="order_date")
    schema = _tagged(schema, "sales_orders", "order_date")

    generated = g.generate(schema)

    assert "sales_orders" not in _by_feature_group(_document(generated))
    assert generated.report[0].startswith(
        "feature group sales_orders has no semantic model: its event time order_date"
    )


def test_the_event_time_is_the_agg_time_when_there_are_several_dates() -> None:
    schema = _with(
        "sales_orders",
        wwi_schema(),
        event_time="shipped",
        columns=(
            *next(t for t in wwi_schema().tables if t.name == "sales_orders").columns,
            C("shipped", "timestamp(6)", "Shipped At"),
        ),
    )

    models = _by_feature_group(_document(g.generate(schema, ask=FakeModel())))

    assert models["sales_orders"]["defaults"] == {"agg_time_dimension": "shipped_at"}


def test_a_table_with_two_dated_parents_takes_the_time_the_model_chose() -> None:
    """Plan Q23: the model picks, and compile records why."""
    schema = wwi_schema()
    shipments = g.SourceTable(
        "sales_shipments",
        1,
        (C("shipment_id", "int"), C("shipped_on", "date", "Shipped On")),
        primary_key=("shipment_id",),
        term="Shipment",
    )
    lines = next(t for t in schema.tables if t.name == "sales_order_lines")
    schema = replace(
        _with(
            "sales_order_lines",
            schema,
            columns=(*lines.columns, C("shipment_id", "int")),
        ),
        tables=(
            *_with(
                "sales_order_lines",
                schema,
                columns=(*lines.columns, C("shipment_id", "int")),
            ).tables,
            shipments,
        ),
        joins=(
            *schema.joins,
            g.Join(
                "sales_order_lines", "shipment_id", "sales_shipments", "shipment_id"
            ),
        ),
    )
    model = wwi_model()
    model.tables["sales_order_lines"] = model.tables["sales_order_lines"].model_copy(
        update={
            "time": "shipment__shipped_on",
            "time_reason": "Revenue is booked when a line ships.",
        }
    )

    generated = g.generate(schema, ask=model)
    found = _by_feature_group(_document(generated))["sales_order_lines"]

    assert _measures(found)["revenue"]["agg_time_dimension"] == "shipment__shipped_on"
    assert found["config"]["meta"]["ontology"] == {
        "proposed": True,
        "time": "shipment__shipped_on",
        "time_reason": "Revenue is booked when a line ships.",
    }
    assert (
        "sales_order_lines aggregates by shipment__shipped_on: Revenue is booked "
        "when a line ships." in generated.report
    )


def test_dimensions_and_measures_follow_the_trino_types() -> None:
    table = g.SourceTable(
        "events",
        2,
        (
            C("event_id", "bigint"),
            C("payload", "json"),
            C("tags", "array<string>"),
            C("at_time", "time(0)"),
            C("happened", "timestamp(0) with time zone"),
            C("day", "date"),
            C("year_opened", "date"),
            C("flag", "boolean"),
            C("amount", "decimal(18,4)"),
            C("note", "varchar(500)"),
            C("blob", "varbinary"),
        ),
        primary_key=("event_id",),
    )
    model = FakeModel(
        tables={
            "events": g.TableProposal(
                measures=[
                    measure("amount_total", "sum", "amount"),
                    measure("latest", "max", "happened"),
                    measure("flags", "sum", "flag"),
                    measure("ids", "sum", "event_id"),
                    measure("payloads", "count", "payload"),
                ],
                time="day_value",
                time_reason="The business day.",
            )
        }
    )

    generated = g.generate(g.Schema((table,)), ask=model)
    [found] = _document(generated)["semantic_models"]

    assert {(d["name"], d["type"]) for d in found["dimensions"]} == {
        ("at_time", "categorical"),
        ("happened", "time"),
        ("day_value", "time"),
        ("year_opened", "time"),
        ("flag", "categorical"),
        ("amount", "categorical"),
        ("note", "categorical"),
        ("blob", "categorical"),
    }
    assert all(
        d["type_params"] == {"time_granularity": "day"}
        for d in found["dimensions"]
        if d["type"] == "time"
    )
    assert found["defaults"] == {"agg_time_dimension": "day_value"}
    assert sorted(_measures(found)) == ["amount_total", "event_count", "latest"]
    report = "\n".join(generated.report)
    assert g.measure_expression("year_opened", "sum", table) == (
        "a sum over year_opened, of type date"
    )
    assert g.measure_expression("note", "average", table) == (
        "a average over note, of type varchar(500)"
    )
    assert g.measure_expression("amount * 2", "median", table) == (
        "no aggregation 'median'"
    )
    assert g.measure_expression("(SELECT 1)", "sum", table) == (
        "'(SELECT 1)' is not a row-level expression"
    )
    for refused in (
        "events.flags left out: a sum over flag, of type boolean",
        "events.ids left out: a sum over the key event_id",
        "events.payloads left out: 'payload' reads payload, of type json",
        "events.payload has no dimension",
        "events.tags has no dimension",
    ):
        assert refused in report


def test_names_follow_the_layers_rules() -> None:
    tables = (
        g.SourceTable(
            "2024 Sales",
            3,
            (
                C("id", "int"),
                C("value", "double", "Value"),
                C("month", "int"),
                C("select", "string"),
                C("Order", "string", "Order"),
            ),
            primary_key=("id",),
        ),
        g.SourceTable(
            "refunds",
            1,
            (C("id", "int"), C("value", "double")),
            primary_key=("id",),
        ),
    )
    taken = g.reserved(
        {
            "models/mine.yml": "semantic_models:\n  - name: refunds\n"
            "    entities: [{name: refund, type: primary}]\nmetrics:\n"
            "  - name: f_2024_sales_count\n    label: Mine\n"
        }
    )

    generated = g.generate(g.Schema(tables), reserved_names=taken)
    models = {m["name"]: m for m in _document(generated)["semantic_models"]}

    # Another file has a semantic model refunds.
    assert set(models) == {"f_2024_sales", "refunds_v1"}
    sales = models["f_2024_sales"]
    assert _elements(sales, "entities") == {("f_2024_sales", "primary", "id")}
    assert _elements(sales, "dimensions") == {
        ("value", "categorical", '"value"'),
        ("month_value", "categorical", '"month"'),
        ("select_value", "categorical", '"select"'),
        ("order", "categorical", '"Order"'),
    }
    metrics = {m["name"] for m in _document(generated)["metrics"]}
    # A metric name another file has is taken under the model's name.
    assert "f_2024_sales_f_2024_sales_count" in metrics
    # The other table's model and key take names no other file has.
    assert model_primary(models["refunds_v1"]) == "refunds_v1"
    # The two models' value dimensions share a name: their primary entities
    # differ, and both are categorical.
    assert ("value", "categorical", '"value"') in _elements(
        models["refunds_v1"], "dimensions"
    )


def test_a_name_kept_from_the_previous_file_stays_and_the_model_is_not_asked_again() -> (
    None
):
    first = g.generate(wwi_schema(), ask=wwi_model())
    previous = g.Previous.parse(first.render())
    again = FakeModel()

    second = g.generate(wwi_schema(), ask=again, previous=previous)

    assert again.asked == []
    assert second.render() == first.render()


def test_a_feature_group_added_since_takes_no_name_a_kept_model_had() -> None:
    first = _document(g.generate(wwi_schema(), ask=wwi_model()))
    previous = g.Previous.parse(yaml.safe_dump(first, sort_keys=False))
    cities = next(t for t in wwi_schema().tables if t.name == "sales_cities")
    # A second mount of sales_cities, without a column; it sorts first.
    renamed = replace(
        cities,
        name="cities_renamed",
        columns=tuple(c for c in cities.columns if c.name != "state_province_id"),
    )
    schema = replace(wwi_schema(), tables=(renamed, *wwi_schema().tables))

    second = _document(g.generate(schema, ask=wwi_model(), previous=previous))

    models = _by_feature_group(second)
    for group, kept in _by_feature_group(first).items():
        assert _elements(models[group], "entities") == _elements(kept, "entities")
        assert _elements(models[group], "dimensions") == _elements(kept, "dimensions")
        assert set(_measures(models[group])) == set(_measures(kept))
    assert {m["name"] for m in first["metrics"]} <= {
        m["name"] for m in second["metrics"]
    }
    assert set(_measures(models["cities_renamed"])) == {"cities_renamed_city_count"}


def test_a_measure_over_a_column_tagged_since_leaves_the_next_publication() -> None:
    previous = g.Previous.parse(g.generate(wwi_schema(), ask=wwi_model()).render())

    schema = _tagged(wwi_schema(), "sales_order_lines", "unit_price")
    generated = g.generate(schema, ask=FakeModel(), previous=previous)
    names = {m["name"] for m in _document(generated)["metrics"]}

    assert "revenue" not in names and "revenue_per_order" not in names
    assert "units" in names
    assert "unit_price" not in str(
        _by_feature_group(_document(generated))["sales_order_lines"]
    )


def test_a_refused_element_is_left_out_with_what_reads_it() -> None:
    generated = g.generate(
        wwi_schema(),
        ask=wwi_model(),
        saved_queries=[
            saved_query(
                Suggestion(
                    "by_status",
                    "Orders by status?",
                    ("order_count",),
                    group_by=("order__status",),
                )
            ),
            saved_query(Suggestion("revenue", "Revenue?", ("revenue",))),
        ],
    )

    assert generated.drop("semantic_model:sales_orders", "RELATION: no catalog")
    names = {m.name for m in generated.metrics}
    assert "order_count" not in names and "revenue_per_order" not in names
    lines = generated.model("sales_order_lines")
    assert lines is not None
    assert "order" not in {e.name for e in lines.entities}
    assert all(m.agg_time is None for m in lines.measures)
    assert [q["name"] for q in generated.saved_queries] == ["revenue"]
    assert generated.drop("metric:revenue", "UNSUPPORTED")
    assert generated.saved_queries == []
    assert not generated.drop("metric:nothing", "no such")
    assert not generated.drop("time_spine:day", "not ours")
    assert generated.drop("semantic_model:sales_products.dimension:category", "EXPR")
    assert "category" not in {
        d.name
        for d in (
            generated.model("sales_products") or g.Model("", wwi_schema().tables[0])
        ).dimensions
    }
    assert (
        "semantic model sales_orders left out: RELATION: no catalog" in generated.report
    )


def test_a_ratio_or_derived_metric_must_read_defined_metrics() -> None:
    model = wwi_model()
    model.metrics = g.MetricProposals(
        metrics=[
            g.ProposedMetric(
                name="margin",
                label="Margin",
                description="Revenue less units.",
                kind="derived",
                numerator=None,
                denominator=None,
                expr="revenue - units",
                metrics=["revenue", "units"],
            ),
            g.ProposedMetric(
                name="bad",
                label="Bad",
                description="Reads a metric that does not exist.",
                kind="ratio",
                numerator="revenue",
                denominator="profit",
                expr=None,
                metrics=[],
            ),
            g.ProposedMetric(
                name="sql",
                label="SQL",
                description="A function call.",
                kind="derived",
                numerator=None,
                denominator=None,
                expr="abs(revenue)",
                metrics=["revenue"],
            ),
        ]
    )

    generated = g.generate(wwi_schema(), ask=model)
    metrics = {m["name"]: m for m in _document(generated)["metrics"]}

    assert metrics["margin"]["type_params"] == {
        "expr": "revenue - units",
        "metrics": [{"name": "revenue"}, {"name": "units"}],
    }
    assert "bad" not in metrics and "sql" not in metrics


def test_without_a_model_the_project_still_counts_every_key() -> None:
    generated = g.generate(wwi_schema())

    assert {m.name for m in generated.metrics} == {
        "city_count",
        "account_count",
        "customer_count",
        "order_line_count",
        "order_count",
        "product_count",
        "state_province_count",
    }


def test_the_schema_is_read_from_the_graph() -> None:
    from auto_ontology.dal.tests.builders import Ontology
    from auto_ontology.hopsworks.tests.fakes import STORE

    schema = _tagged(wwi_schema(), "sales_customers", "name")
    build_graph(Ontology(), schema, STORE)

    read = g.read_schema(STORE, {"sales_orders": "order_date"})

    assert set(read.joins) == set(schema.joins)
    found = {t.name: t for t in read.tables}
    assert found["sales_orders"].event_time == "order_date"
    assert found["sales_orders"].primary_key == ("order_id",)
    assert found["sales_orders"].term == "Sales Order"
    assert found["sales_customers"].column("name") == C(
        "name", "string", "Customer Name", pii=True
    )
    assert found["sales_orders"].column("status") == C(
        "status", "string", "Status", samples=("Delivered",)
    )
    assert found["sales_orders"].column("order_date") == C(
        "order_date", "date", "Order Date", "When it was ordered."
    )
    expected = g.generate(
        _with("sales_orders", schema, event_time="order_date"), ask=wwi_model()
    )
    assert g.generate(read, ask=wwi_model()).render() == expected.render()


def test_a_documents_description_of_a_column_or_table_is_the_layers() -> None:
    from auto_ontology.dal import documents
    from auto_ontology.dal.tests.builders import Ontology
    from auto_ontology.documents.items import Citation, DescriptionItem, Extraction
    from auto_ontology.documents.writes import DocumentInfo, build
    from auto_ontology.hopsworks.tests.fakes import STORE
    from auto_ontology.store import cypher

    schema = wwi_schema()
    build_graph(Ontology(), schema, STORE)
    ids = {
        (row["table"], row["column"]): (row["table_id"], row["id"])
        for row in cypher.read(
            "MATCH (x:Table)-[:CONTAINS]->(c:Column)\n"
            "RETURN x.name AS table, x.id AS table_id, c.name AS column, c.id AS id"
        )
    }
    table_id, status = ids[("sales_orders", "status")]
    _, order_date = ids[("sales_orders", "order_date")]
    cypher.write(
        "MATCH (:Column {id: $id})-[:HAS_ATTRIBUTE]->(a:ColumnAttribute)\n"
        "SET a.certified = true",
        id=order_date,
    )
    cited = Citation("p", "q")
    extraction = Extraction(
        descriptions=[
            DescriptionItem(
                table_id, status, "sales_orders", "status", "From the handbook.", cited
            ),
            DescriptionItem(
                table_id, order_date, "sales_orders", "order_date", "Not this.", cited
            ),
            DescriptionItem(
                table_id, None, "sales_orders", None, "One row per order.", cited
            ),
        ]
    )
    info = DocumentInfo("d" * 32, "Resources/h.md", "h.md", ("glossary",), "h")
    documents.write_document(build(info, extraction, documents.snapshot()), 1)

    found = {t.name: t for t in g.read_schema(STORE).tables}["sales_orders"]

    assert found.column("status").description == "From the handbook."
    assert found.column("order_date").description == "When it was ordered."
    assert found.description == "One row per order."
