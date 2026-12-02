# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Chat as a semantic query (plan D42) against a fake gateway serving the
project the generator published for wwi: the five example questions, a
listing, "no dimension or join for this", the repair loop, and what an
answer carries. The model is scripted: what is under test is what it is
shown, how its reply is checked, and what the gateway is asked."""

from __future__ import annotations

import json
from typing import Any

import pytest

from auto_ontology.hopsworks.semantic_project import Project, QueryRequest
from auto_ontology.hopsworks.tests.semantic_fakes import FakeSemanticLayerError
from auto_ontology.retrieval.semantic_chat.chat import MAX_ROWS, REPAIRS
from auto_ontology.retrieval.semantic_chat.tests.support import (
    FakeAsk,
    chat,
    events,
    meaning,
    reply,
    result,
    wwi_system,
)

DELIVERED = "{{ Dimension('order__status') }} = 'Delivered'"
#: The five wwi questions, what the model replies to each, and what the
#: gateway is asked for it.
FIVE: dict[str, tuple[dict[str, Any], dict[str, Any], list[str]]] = {
    "How many orders were placed in March 2025?": (
        dict(metrics=["order_count"], time_start="2025-03-01", time_end="2025-03-31"),
        {
            "metrics": ["order_count"],
            "time_range": {"start": "2025-03-01", "end": "2025-03-31"},
        },
        ["order_count", "metric_time (time: day|week|month|quarter|year)"],
    ),
    "What is the total revenue of delivered orders?": (
        dict(metrics=["total_line_amount"], where=[DELIVERED]),
        {"metrics": ["total_line_amount"], "where": [DELIVERED]},
        ["total_line_amount", "order__status"],
    ),
    "Which state has the most customers?": (
        dict(
            metrics=["customer_count"],
            group_by=["city__state_province__state_province_name"],
            order_by=["-customer_count"],
            limit=1,
        ),
        {
            "metrics": ["customer_count"],
            "group_by": ["city__state_province__state_province_name"],
            "order_by": ["-customer_count"],
            "limit": 1,
        },
        ["customer_count", "city__state_province__state_province_name"],
    ),
    "Which products have fewer than 20 in stock?": (
        dict(
            kind="listing",
            group_by=["product__product_name"],
            filters=[("product__stock_on_hand", "<", "20")],
        ),
        {
            "metrics": [],
            "group_by": ["product__product_name"],
            "filters": [{"group_by": "product__stock_on_hand", "op": "<", "value": 20}],
        },
        ["- product__product_name", "- product__stock_on_hand"],
    ),
    "Who is the top salesperson by revenue of delivered orders?": (
        dict(
            metrics=["total_line_amount"],
            group_by=["order__salesperson"],
            where=[DELIVERED],
            order_by=["-total_line_amount"],
            limit=1,
        ),
        {
            "metrics": ["total_line_amount"],
            "group_by": ["order__salesperson"],
            "where": [DELIVERED],
            "order_by": ["-total_line_amount"],
            "limit": 1,
        },
        ["total_line_amount", "order__salesperson", "order__status"],
    ),
}
#: Revenue is found by meaning: no name or label of the generated project says
#: it, the metric's description does, which the vectors read.
REVENUE = meaning({"revenue": ["total_line_amount"]})


def _executed(fake: Any) -> list[dict[str, Any]]:
    return [
        {k: v for k, v in call[1].items() if k != "dataframe_type"}
        for call in fake.calls
        if call[0] == "execute"
    ]


@pytest.mark.parametrize("question", list(FIVE))
def test_the_five_wwi_questions_ask_the_gateway_what_answered_them(
    question: str,
) -> None:
    fake, _ = wwi_system()
    replied, expected, shown = FIVE[question]
    ask = FakeAsk([reply(**replied)])

    found = events(chat(fake, ask, search=REVENUE), question)

    for name in shown:
        assert name in ask.prompt(), name
    assert _executed(fake) == [expected]
    answer = result(found)
    record = answer["semantic_query"]
    assert (
        record["request"]
        == QueryRequest(
            **{
                k: tuple(v)
                if k in ("metrics", "group_by", "where", "order_by")
                else (
                    tuple((f["group_by"], f["op"], f["value"]) for f in v)
                    if k == "filters"
                    else (v["start"], v["end"])
                    if k == "time_range"
                    else v
                )
                for k, v in expected.items()
            }
        ).record()
    )
    assert (record["project"], record["build"]) == ("sales_ontology_p3", 100)
    assert answer["sql_code"] == record["sql"]
    assert answer["sql_code"].startswith("SELECT /* fake plan */")
    planned = [e for e in found if e["type"] == "sql"]
    assert [e["sql"] for e in planned] == [answer["sql_code"]]
    assert planned[0]["semantic_query"]["request"] == record["request"]


def test_an_answer_carries_the_rows_and_what_the_gateway_said_of_the_run() -> None:
    fake, _ = wwi_system()
    fake.rows = lambda request: [{"order_count": 14}]
    fake.answered = {"cache": "bypass", "served_from": "export:monthly"}
    ask = FakeAsk([reply(metrics=["order_count"], explanation="Orders in March.")])

    found = events(chat(fake, ask), "How many orders were placed?")

    answer = result(found)
    assert json.loads(answer["sql_response_from_db"][0]) == [{"order_count": 14}]
    assert answer["sql_columns"] == ["order_count"]
    assert answer["response"] == "order_count: 14."
    record = answer["semantic_query"]
    assert (record["kind"], record["build"], record["rows"], record["cut"]) == (
        "metric_query",
        100,
        1,
        False,
    )
    assert (record["cache"], record["served_from"], record["truncated"]) == (
        "bypass",
        "export:monthly",
        False,
    )
    assert record["explanation"] == "Orders in March."
    steps = [(e["node"], e["phase"]) for e in found if e["type"] == "step"]
    assert steps == [
        ("semantic_retrieve", "start"),
        ("semantic_retrieve", "end"),
        ("semantic_plan", "start"),
        ("semantic_plan", "end"),
        ("semantic_query", "start"),
        ("semantic_query", "end"),
    ]


def test_an_answer_keeps_at_most_a_thousand_rows_and_says_it_was_cut() -> None:
    fake, _ = wwi_system()
    fake.rows = lambda request: [{"product__product_name": str(i)} for i in range(1500)]
    ask = FakeAsk([reply("listing", group_by=["product__product_name"])])

    answer = result(events(chat(fake, ask), "List the products"))

    assert len(json.loads(answer["sql_response_from_db"][0])) == MAX_ROWS
    assert (answer["semantic_query"]["rows"], answer["semantic_query"]["cut"]) == (
        1500,
        True,
    )
    assert "the first 1000 of 1500 rows" in answer["response"]


def test_a_listing_of_every_row_asks_for_the_rows_through_rest_on_an_older_client() -> (
    None
):
    """A listing that wants every row, not each distinct one, needs
    ``applyGroupBy: false``, which only the gateway's REST route takes on a
    client from before HWORKS-3965 (plan fact 2)."""
    fake, _ = wwi_system()
    fake.execute = None  # type: ignore[assignment]
    sent: list[tuple[str, str, Any]] = []

    def gateway(method: str, resource: str, body: Any) -> tuple[Any, dict[str, str]]:
        sent.append((method, resource, body))
        if resource == "sql":
            return {"sql": "SELECT name FROM products"}, {}
        return (
            {
                "columns": [{"name": "product__product_name", "type": "VARCHAR"}],
                "rows": [["Office desk toy"], ["Ride on toy sedan car"]],
                "sql": "SELECT name FROM products",
                "buildId": 100,
                "stale": False,
                "truncated": False,
            },
            {"X-Semantic-Cache": "bypass"},
        )

    ask = FakeAsk(
        [
            reply(
                "listing",
                group_by=["product__product_name"],
                filters=[("product__stock_on_hand", "<", "20")],
                every_row=True,
            )
        ]
    )
    the_chat = chat(fake, ask)
    the_chat.open_project = lambda: Project(fake, gateway=gateway)

    answer = result(events(the_chat, "List every product with fewer than 20 in stock"))

    body = {
        "metrics": [],
        "groupBy": [{"name": "product__product_name"}],
        "filters": [
            {"groupBy": {"name": "product__stock_on_hand"}, "op": "<", "value": 20}
        ],
        "limit": MAX_ROWS + 1,
        "applyGroupBy": False,
    }
    assert sent == [("POST", "sql", body), ("POST", "query", body)]
    assert json.loads(answer["sql_response_from_db"][0]) == [
        {"product__product_name": "Office desk toy"},
        {"product__product_name": "Ride on toy sedan car"},
    ]
    record = answer["semantic_query"]
    assert (record["kind"], record["cache"], answer["sql_code"]) == (
        "listing",
        "bypass",
        "SELECT name FROM products",
    )
    assert record["request"]["apply_group_by"] is False


def test_a_distinct_listing_asks_the_client_for_each_combination_once() -> None:
    fake, _ = wwi_system()
    ask = FakeAsk([reply("listing", group_by=["product__product_category"])])

    events(chat(fake, ask), "Which product categories are there?")

    assert _executed(fake) == [
        {"metrics": [], "group_by": ["product__product_category"]}
    ]


def test_no_dimension_or_join_is_said_and_runs_nothing() -> None:
    """The customer's name is tagged PII, so no dimension covers it; a group-by
    the model makes up is refused before the gateway is asked."""
    fake, _ = wwi_system(pii=[("sales_customers", "name")])
    unnamed = reply(
        "no_dimension",
        metrics=["total_line_amount"],
        missing="a dimension for the customer's name",
        explanation="Revenue exists; the customer's name does not.",
    )
    ask = FakeAsk(
        [
            reply(metrics=["total_line_amount"], group_by=["order__customer__name"]),
            unnamed,
            unnamed,
        ]
    )

    answer = result(
        events(chat(fake, ask, search=REVENUE), "Revenue by customer name?")
    )

    assert (
        "total_line_amount cannot be grouped or filtered by order__customer__name"
        in (ask.prompt(1))
    )
    shown = ask.prompt(2)
    assert shown.startswith("Before answering no_dimension, read the full group-by")
    assert "- total_line_amount: " in shown and "order__customer__name" not in shown
    assert "a dimension for the customer's name" in answer["response"]
    record = answer["semantic_query"]
    assert (record["kind"], record["missing"], record["request"]) == (
        "no_dimension",
        "a dimension for the customer's name",
        None,
    )
    assert answer["sql_code"] == "" and answer["sql_response_from_db"] is None
    assert not [c for c in fake.calls if c[0] in ("sql", "execute")]


STATE = "city__state_province__state_province_name"
BY_STATE = dict(
    metrics=["customer_count"], group_by=[STATE], order_by=["-customer_count"], limit=1
)


@pytest.mark.parametrize(
    "missing",
    [
        "a group-by such as state_province__state_province_name in the metric's set",
        "customer__city__state_province__state_province_name for customer_count",
        f"{STATE}, which the listing does not show",
    ],
    ids=["the listing's name", "another path", "its own name"],
)
def test_no_dimension_for_a_dimension_the_metric_offers_is_repaired(
    missing: str,
) -> None:
    """A no_dimension for a dimension the metric offers is repaired: asked
    which state has the most customers and how a sales order is taken, a
    plan that says customer_count has no state name is shown the one the
    gateway lists for it."""
    fake, _ = wwi_system()
    ask = FakeAsk(
        [
            reply("no_dimension", metrics=["customer_count"], missing=missing),
            reply(**BY_STATE),
        ]
    )

    answer = result(events(chat(fake, ask), "Which state has the most customers?"))

    assert ask.prompt(1).startswith(
        f"The semantic layer refused that: customer_count can be grouped and "
        f"filtered by {STATE}, which is what is said to be missing"
    )
    assert answer["semantic_query"]["kind"] == "metric_query"
    assert _executed(fake) == [BY_STATE]


def test_no_dimension_for_a_dimension_missing_indeed_stands() -> None:
    fake, _ = wwi_system()
    missing = f"{STATE} is there, but order__supplier__supplier_name is not"
    ask = FakeAsk(
        [reply("no_dimension", metrics=["customer_count"], missing=missing)] * 2
    )

    answer = result(events(chat(fake, ask), "Customers per state and supplier?"))

    assert len(ask.asked) == 2
    assert "- customer_count: customer__customer_category" in ask.prompt(1)
    assert answer["semantic_query"]["kind"] == "no_dimension"


@pytest.mark.parametrize("named", [["customer_count"], []], ids=["named", "unnamed"])
def test_no_dimension_said_in_prose_is_shown_the_full_group_by_sets_once(
    named: list[str],
) -> None:
    """A no_dimension whose missing is prose ("a customer-to-state grouping
    path ..."), which names no group-by, never stands before the plan was
    shown the full group-by set of the metric it names, or of every
    candidate metric."""
    fake, _ = wwi_system()
    prose = reply(
        "no_dimension",
        metrics=named,
        missing="A customer-to-state grouping path for the metric query.",
    )
    customers = meaning({"customer": ["customer_count"]})
    ask = FakeAsk([prose, reply(**BY_STATE)])

    answer = result(
        events(chat(fake, ask, search=customers), "Which state has the most customers?")
    )

    shown = ask.prompt(1)
    assert shown.startswith("Before answering no_dimension, read the full group-by")
    assert STATE in shown and "answer the metric_query with it" in shown
    assert answer["semantic_query"]["kind"] == "metric_query"
    assert _executed(fake) == [BY_STATE]


def test_a_metric_grouped_by_the_listings_name_is_told_its_own() -> None:
    fake, _ = wwi_system()
    listing_name = "state_province__state_province_name"
    ask = FakeAsk(
        [reply(**{**BY_STATE, "group_by": [listing_name]}), reply(**BY_STATE)]
    )

    events(chat(fake, ask), "Which state has the most customers?")

    assert (
        f"customer_count cannot be grouped or filtered by {listing_name}; it can by "
        f"{STATE}, the same dimension"
    ) in ask.prompt(1)
    assert _executed(fake) == [BY_STATE]


BY_STATE_KEY = {**BY_STATE, "group_by": ["city__state_province"]}


def test_a_query_grouped_by_an_entity_alone_is_shown_what_names_it() -> None:
    """Asked which state has the most customers, a plan that groups by the
    entity alone, whose answer would name the state by its key, is shown
    the dimensions that name it."""
    fake, _ = wwi_system()
    ask = FakeAsk([reply(**BY_STATE_KEY), reply(**BY_STATE)])

    answer = result(events(chat(fake, ask), "Which state has the most customers?"))

    shown = ask.prompt(1)
    assert shown.startswith("city__state_province is an entity")
    assert STATE in shown and "only if the question asks for the ids" in shown
    assert answer["semantic_query"]["kind"] == "metric_query"
    assert _executed(fake) == [BY_STATE]


def test_a_query_that_keeps_the_entity_once_shown_runs() -> None:
    fake, _ = wwi_system()
    ask = FakeAsk([reply(**BY_STATE_KEY)] * 2)

    events(chat(fake, ask), "List the state ids by number of customers")

    assert len(ask.asked) == 2
    assert _executed(fake) == [BY_STATE_KEY]


def test_an_entity_grouped_beside_its_name_is_not_questioned() -> None:
    fake, _ = wwi_system()
    both = {**BY_STATE, "group_by": ["city__state_province", STATE]}
    ask = FakeAsk([reply(**both)])

    events(chat(fake, ask), "Customers per state, with the state's id")

    assert len(ask.asked) == 1
    assert _executed(fake) == [both]


def test_a_refusal_of_the_plan_is_given_back_and_the_repair_runs() -> None:
    fake, _ = wwi_system()
    fake.sql_refusals = ["metric_time__hour is finer than the day agg time dimension"]
    ask = FakeAsk(
        [
            reply(metrics=["order_count"], group_by=["metric_time__day"]),
            reply(metrics=["order_count"], group_by=["metric_time__month"]),
        ]
    )

    found = events(chat(fake, ask), "Orders per month")

    assert "finer than the day agg time dimension" in ask.prompt(1)
    assert _executed(fake) == [
        {"metrics": ["order_count"], "group_by": ["metric_time__month"]}
    ]
    assert result(found)["semantic_query"]["kind"] == "metric_query"


def test_three_repairs_at_most_then_the_question_is_refused_in_words() -> None:
    fake, _ = wwi_system()
    ask = FakeAsk([reply(metrics=["revenue"]) for _ in range(REPAIRS + 1)])

    answer = result(events(chat(fake, ask), "What is the revenue?"))

    assert len(ask.asked) == REPAIRS + 1
    assert "the semantic project has no metric revenue" in answer["response"]
    assert answer["semantic_query"]["kind"] == "refused"
    assert not [c for c in fake.calls if c[0] in ("sql", "execute")]


# ---------------------------------------------------------------------------
# A key tagged PII (plan D46, revised for keys): it joins and counts its own
# table, and its values are never returned. The gateway accepts an entity as a
# group-by and in an Entity() filter, and chat runs as the app's login, so chat
# is where it is enforced.
# ---------------------------------------------------------------------------

CUSTOMER_KEY = [("sales_customers", "customer_id")]


def _shown(prompt: str) -> str:
    """The group-by sets and listings of a prompt, without the line that
    names what is not to be used."""
    return "\n".join(
        line for line in prompt.splitlines() if not line.startswith("Not to be used")
    )


def test_customers_by_state_still_answer_through_the_personal_key() -> None:
    fake, _ = wwi_system(pii=CUSTOMER_KEY)
    ask = FakeAsk(
        [
            reply(
                metrics=["customer_count"],
                group_by=["city__state_province__state_province_name"],
                order_by=["-customer_count"],
                limit=1,
            )
        ]
    )

    events(chat(fake, ask), "Which state has the most customers?")

    assert "customer_count" in ask.prompt()
    assert _executed(fake) == [
        {
            "metrics": ["customer_count"],
            "group_by": ["city__state_province__state_province_name"],
            "order_by": ["-customer_count"],
            "limit": 1,
        }
    ]


def test_orders_per_customer_are_never_grouped_by_the_customer() -> None:
    fake, _ = wwi_system(pii=CUSTOMER_KEY)
    ask = FakeAsk(
        [
            reply(metrics=["order_count"], group_by=["customer"]),
            reply(metrics=["order_count"], where=["{{ Entity('customer') }} = 42"]),
            reply(
                metrics=["order_count"], order_by=["customer"], group_by=["customer"]
            ),
            reply("no_dimension", missing="the customer's key is personal data"),
        ]
    )

    answer = result(events(chat(fake, ask), "How many orders per customer?"))

    shown = _shown(ask.prompt(0))
    assert "customer (entity)" not in shown
    assert "customer__customer_category" in shown, "a join through the key stays"
    assert "Not to be used, they read personal data: customer" in ask.prompt(0)
    for attempt in (1, 2, 3):
        assert "customer read personal data" in ask.prompt(attempt)
    assert answer["semantic_query"]["kind"] == "no_dimension"
    assert _executed(fake) == []


def test_a_foreign_entity_that_points_at_the_personal_key_is_refused_too() -> None:
    """The order lines reach the customer through the order: ``order__customer``
    is the same key under a path, and its column on the orders is not tagged."""
    fake, _ = wwi_system(pii=CUSTOMER_KEY)
    ask = FakeAsk(
        [
            reply(metrics=["total_line_amount"], group_by=["order__customer"]),
            reply(
                metrics=["total_line_amount"],
                group_by=["order__customer__customer_category"],
            ),
        ]
    )

    events(chat(fake, ask, search=REVENUE), "Revenue per customer category")

    assert "order__customer (entity)" not in _shown(ask.prompt(0))
    assert "order__customer read personal data" in ask.prompt(1)
    assert _executed(fake) == [
        {
            "metrics": ["total_line_amount"],
            "group_by": ["order__customer__customer_category"],
        }
    ]


def test_without_the_artifact_every_entity_is_withheld() -> None:
    fake, _ = wwi_system()

    def refused(build_id: Any = None) -> Any:
        raise FakeSemanticLayerError(403, "SEMANTIC_LAYER_FORBIDDEN")

    fake.get_artifact = refused  # type: ignore[method-assign]
    ask = FakeAsk(
        [
            reply(metrics=["order_count"], group_by=["order"]),
            reply(metrics=["order_count"], group_by=["order__status"]),
        ]
    )

    events(chat(fake, ask), "Orders per status")

    assert "order read personal data" in ask.prompt(1)
    assert _executed(fake) == [
        {"metrics": ["order_count"], "group_by": ["order__status"]}
    ]


def test_a_named_entity_is_given_as_its_group_by_and_stored_value() -> None:
    fake, _ = wwi_system()
    ask = FakeAsk(
        [
            reply(
                metrics=["total_line_amount"],
                filters=[("order__salesperson", "=", '"Archer Lamble"')],
            )
        ]
    )
    anchor = {
        "phrase": "Archer",
        "kind": "entity",
        "tbl": "sales_mysql.sales_orders",
        "col": "salesperson",
        "stored_value": "Archer Lamble",
        "entity": 'Salesperson "Archer Lamble"',
    }

    events(chat(fake, ask, search=REVENUE), "Revenue of Archer", anchors=[anchor])

    assert '- "Archer": order__salesperson = "Archer Lamble"' in ask.prompt()
    assert _executed(fake)[0]["filters"] == [
        {"group_by": "order__salesperson", "op": "=", "value": "Archer Lamble"}
    ]


def test_a_question_about_the_ontology_is_answered_from_it_without_a_query() -> None:
    fake, _ = wwi_system()
    ask = FakeAsk([reply("information", answer="A product is an item for sale.")])

    answer = result(events(chat(fake, ask), "What is a product?"))

    assert "TERM Product" in ask.prompt()
    assert answer["response"] == "A product is an item for sale."
    assert answer["semantic_query"]["kind"] == "information"
    assert not [c for c in fake.calls if c[0] in ("sql", "execute")]


def test_the_group_bys_are_asked_once_per_build_and_metric() -> None:
    fake, _ = wwi_system()
    ask = FakeAsk([reply(metrics=["order_count"]), reply(metrics=["order_count"])])
    the_chat = chat(fake, ask)

    events(the_chat, "How many orders?")
    first = [c for c in fake.calls if c[0] == "group_bys"]
    events(the_chat, "How many orders?")
    second = [c for c in fake.calls if c[0] == "group_bys"]

    assert ("group_bys", ["order_count"]) in first
    assert len([c for c in first if c == ("group_bys", ["order_count"])]) == 1
    assert second == first


def test_a_project_that_serves_no_build_ends_the_question_with_an_error() -> None:
    fake, _ = wwi_system()
    fake.current_build_id = None
    found = events(chat(fake, FakeAsk([])), "How many orders?")

    assert found[-1]["type"] == "error"
    assert "serves no build" in found[-1]["message"]


def test_a_query_the_gateway_fails_ends_with_an_error_after_its_plan() -> None:
    fake, _ = wwi_system()
    fake.failing_metrics = {"order_count": "the query failed on Trino"}
    found = events(chat(fake, FakeAsk([reply(metrics=["order_count"])])), "Orders?")

    assert [e["type"] for e in found][-3:] == ["sql", "step", "error"]
    assert "could not run the query" in found[-1]["message"]
