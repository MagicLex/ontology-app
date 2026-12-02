# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""A saved answer's query run again (:meth:`SemanticChat.rerun`) against the
fake gateway serving the wwi project: it asks no model, is checked as a
question's query is, and says apart a query the served build refuses from a
semantic layer that fails."""

from __future__ import annotations

import json
from typing import Any

import pytest
import yaml

from auto_ontology.hopsworks.semantic_project import QueryRequest
from auto_ontology.hopsworks.tests.semantic_fakes import FakeSemanticLayerError
from auto_ontology.retrieval.semantic_chat.chat import (
    MAX_ROWS,
    PersonalDataRefused,
    QueryFailed,
    QueryRefused,
)
from auto_ontology.retrieval.semantic_chat.tests.support import (
    FakeAsk,
    chat,
    wwi_system,
)

CUSTOMER_KEY = [("sales_customers", "customer_id")]


def _record(**fields: Any) -> dict[str, Any]:
    """A request as an answer's ``semantic_query`` keeps it."""
    return QueryRequest(
        **{
            name: tuple(value) if isinstance(value, list) else value
            for name, value in fields.items()
        }
    ).record()


def _executed(fake: Any) -> list[dict[str, Any]]:
    return [
        {k: v for k, v in call[1].items() if k != "dataframe_type"}
        for call in fake.calls
        if call[0] == "execute"
    ]


def test_a_stored_query_is_run_again_without_a_model() -> None:
    fake, _ = wwi_system()
    fake.rows = lambda request: [
        {"order__status": "Delivered", "order_count": 31},
        {"order__status": "Cancelled", "order_count": 4},
    ]
    fake.answered = {"cache": "hit", "served_from": None}
    ask = FakeAsk([])
    stored = _record(
        metrics=["order_count"],
        group_by=["order__status"],
        order_by=["-order_count"],
        time_range=("2025-03-01", "2025-03-31"),
    )

    answer = chat(fake, ask).rerun(stored)

    assert ask.asked == []
    assert _executed(fake) == [
        {
            "metrics": ["order_count"],
            "group_by": ["order__status"],
            "order_by": ["-order_count"],
            "time_range": {"start": "2025-03-01", "end": "2025-03-31"},
        }
    ]
    assert json.loads(answer["sql_response_from_db"][0]) == fake.rows({})
    assert answer["sql_columns"] == ["order__status", "order_count"]
    record = answer["semantic_query"]
    assert record["request"] == stored
    assert (record["kind"], record["project"], record["build"]) == (
        "metric_query",
        "sales_ontology_p3",
        100,
    )
    assert (record["rows"], record["cut"], record["cache"]) == (2, False, "hit")
    assert record["sql"] == answer["sql_code"]
    assert answer["sql_code"].startswith("SELECT /* fake plan */")


def test_a_listing_keeps_its_kind_and_at_most_a_thousand_rows() -> None:
    fake, _ = wwi_system()
    fake.rows = lambda request: [{"product__product_name": str(i)} for i in range(1500)]
    stored = _record(group_by=["product__product_name"], limit=MAX_ROWS + 1)

    answer = chat(fake, FakeAsk([])).rerun(stored, "listing")

    record = answer["semantic_query"]
    assert (record["kind"], record["rows"], record["cut"]) == ("listing", 1500, True)
    assert len(json.loads(answer["sql_response_from_db"][0])) == MAX_ROWS


def test_a_metric_the_served_build_no_longer_has_is_refused_and_runs_nothing() -> None:
    fake, _ = wwi_system()
    the_chat = chat(fake, FakeAsk([]))
    stored = _record(metrics=["order_count"], group_by=["order__status"])
    the_chat.rerun(stored)
    [generated] = [path for path in fake.files if path.endswith((".yml", ".yaml"))]
    project = yaml.safe_load(fake.files[generated])
    project["metrics"] = [m for m in project["metrics"] if m["name"] != "order_count"]
    fake.serve({generated: yaml.safe_dump(project)})

    with pytest.raises(QueryRefused, match="has no metric order_count"):
        the_chat.rerun(stored)

    assert len(_executed(fake)) == 1, "only the run on the earlier build"


def test_a_group_by_the_metric_does_not_offer_is_refused() -> None:
    fake, _ = wwi_system()
    stored = _record(metrics=["customer_count"], group_by=["product__product_name"])

    with pytest.raises(QueryRefused, match="cannot be grouped or filtered by"):
        chat(fake, FakeAsk([])).rerun(stored)

    assert not [c for c in fake.calls if c[0] in ("sql", "execute")]


def test_a_query_over_a_key_tagged_personal_since_it_was_saved_is_refused() -> None:
    fake, _ = wwi_system(pii=CUSTOMER_KEY)
    stored = _record(metrics=["order_count"], group_by=["customer"])

    with pytest.raises(PersonalDataRefused, match="customer read personal data"):
        chat(fake, FakeAsk([])).rerun(stored)

    assert not [c for c in fake.calls if c[0] in ("sql", "execute")]


def test_personal_data_is_said_before_any_other_refusal_of_the_query() -> None:
    """A caller drops what such a query returned before, whatever else the
    served build would refuse of it."""
    fake, _ = wwi_system(pii=CUSTOMER_KEY)
    stored = _record(metrics=["gone_metric"], group_by=["order__customer"])

    with pytest.raises(PersonalDataRefused, match="order__customer read personal"):
        chat(fake, FakeAsk([])).rerun(stored)


def test_a_query_over_an_entity_of_a_build_that_cannot_be_read_fails() -> None:
    """Whether the entity's key is tagged PII cannot be told without the
    build's definition: the query is not run, and as a failure, not a
    refusal for personal data, so a caller keeps what it had. A query that
    names no entity runs."""
    fake, _ = wwi_system()

    def unreadable(build_id: int | None = None) -> Any:
        raise FakeSemanticLayerError(503, "the artifact store is restarting")

    fake.get_artifact = unreadable  # type: ignore[method-assign]
    the_chat = chat(fake, FakeAsk([]))

    with pytest.raises(QueryFailed, match="cannot be told whether"):
        the_chat.rerun(_record(metrics=["order_count"], group_by=["customer"]))
    assert _executed(fake) == []

    the_chat.rerun(_record(metrics=["order_count"], group_by=["order__status"]))
    assert len(_executed(fake)) == 1


def test_what_reads_personal_data_now_is_told_with_no_query() -> None:
    fake, _ = wwi_system(pii=CUSTOMER_KEY)

    personal, unsure = chat(fake, FakeAsk([])).personal_now()

    assert personal.covers("customer") and personal.covers("order__customer")
    assert not personal.covers("order__status")
    assert not unsure
    assert not [c for c in fake.calls if c[0] in ("query", "sql", "execute")]


STATE_COLUMN = ("sales_state_provinces", "name")


@pytest.mark.parametrize(
    "name",
    [
        "state_province__state_province_name",
        "city__state_province__state_province_name",
        "customer__city__state_province__state_province_name",
    ],
)
def test_a_dimension_over_a_tagged_column_is_personal_under_any_path(name: str) -> None:
    fake, _ = wwi_system(pii=[STATE_COLUMN])
    the_chat = chat(fake, FakeAsk([]))
    stored = _record(metrics=["customer_count"], group_by=[name])

    personal, _ = the_chat.personal_now()
    assert personal.covers(name)
    assert not personal.covers("city__city_name")
    with pytest.raises(PersonalDataRefused, match=name):
        the_chat.rerun(stored)
    assert _executed(fake) == []


def test_every_dimension_that_reads_a_tagged_column_is_personal() -> None:
    """The graph records one group-by for a column; the served build may
    define more, computed ones among them."""
    fake, _ = wwi_system(pii=[STATE_COLUMN])
    [generated] = [path for path in fake.files if path.endswith((".yml", ".yaml"))]
    project = yaml.safe_load(fake.files[generated])
    [model] = [
        m
        for m in project["semantic_models"]
        if any(d["name"] == "state_province_name" for d in m.get("dimensions") or ())
    ]
    for name, expr in (("state_caps", "upper(name)"), ("region", "1")):
        model["dimensions"].append({"name": name, "type": "categorical", "expr": expr})
    fake.serve({generated: yaml.safe_dump(project)})

    personal, _ = chat(fake, FakeAsk([])).personal_now()

    assert personal.covers("state_province__state_caps")
    assert personal.covers("city__state_province__state_caps")
    assert not personal.covers("state_province__region")


def test_a_refusal_for_another_reason_is_not_one_for_personal_data() -> None:
    fake, _ = wwi_system(pii=CUSTOMER_KEY)
    stored = _record(metrics=["gone_metric"], group_by=["order__status"])

    with pytest.raises(QueryRefused, match="has no metric gone_metric") as refused:
        chat(fake, FakeAsk([])).rerun(stored)

    assert not isinstance(refused.value, PersonalDataRefused)


def test_a_plan_the_gateway_refuses_is_a_refusal_of_the_query() -> None:
    fake, _ = wwi_system()
    fake.sql_refusals = ["metric_time__hour is finer than the day agg time dimension"]
    stored = _record(metrics=["order_count"], group_by=["metric_time__day"])

    with pytest.raises(QueryRefused, match="finer than the day"):
        chat(fake, FakeAsk([])).rerun(stored)

    assert _executed(fake) == []


def test_a_query_the_gateway_fails_is_a_failure_not_a_refusal() -> None:
    fake, _ = wwi_system()
    fake.failing_metrics = {"order_count": "the query failed on Trino"}

    with pytest.raises(QueryFailed, match="could not run the query.*Trino"):
        chat(fake, FakeAsk([])).rerun(_record(metrics=["order_count"]))


def test_no_served_build_and_a_gateway_that_does_not_answer_are_failures() -> None:
    fake, _ = wwi_system()
    the_chat = chat(fake, FakeAsk([]))
    stored = _record(metrics=["order_count"])

    fake.current_build_id = None
    with pytest.raises(QueryFailed, match="serves no build"):
        the_chat.rerun(stored)

    def down() -> Any:
        raise FakeSemanticLayerError(503, "the gateway is restarting")

    fake.serving = down  # type: ignore[method-assign]
    with pytest.raises(QueryFailed, match="does not answer.*restarting"):
        the_chat.rerun(stored)


def test_a_system_without_a_semantic_project_is_a_failure() -> None:
    from auto_ontology.retrieval.semantic_chat.chat import SemanticChat

    nothing = SemanticChat(open_project=lambda: None, write=None, cite=None)

    with pytest.raises(QueryFailed, match="no semantic project yet"):
        nothing.rerun(_record(metrics=["order_count"]))
    with pytest.raises(QueryFailed, match="no semantic project yet"):
        nothing.personal_now()


def test_a_semantic_project_that_cannot_be_opened_is_a_failure() -> None:
    from auto_ontology.retrieval.semantic_chat.chat import SemanticChat

    def unreachable() -> Any:
        raise ConnectionError("Hopsworks does not answer")

    closed = SemanticChat(open_project=unreachable, write=None, cite=None)

    with pytest.raises(QueryFailed, match="cannot be opened: Hopsworks does not"):
        closed.personal_now()
