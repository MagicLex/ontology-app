# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""A metric drafted for a question no metric answers (plan D43): offered in
the chat turn once the layer accepts it as an unsaved file, refused for
personal data or an ``UNSUPPORTED`` shape, stored for its asker, and
confirmed: saved, compiled, served and answered in ``FOLLOW``, waiting for a
promotion in ``PINNED``, withdrawn when ``INVALID``, one at a time."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
import yaml

from auto_ontology.dal import metrics as dal_metrics
from auto_ontology.dal import schema as s
from auto_ontology.dal.metric_drafts import get_draft
from auto_ontology.hopsworks.semantic_mirror import mirror
from auto_ontology.hopsworks.semantic_project import Project
from auto_ontology.hopsworks.tests.semantic_fakes import (
    FakeIssue,
    FakeSemanticLayerError,
    FakeSemanticProject,
    etag_of,
)
from auto_ontology.retrieval.semantic_chat import drafts
from auto_ontology.retrieval.semantic_chat.chat import REPAIRS
from auto_ontology.retrieval.semantic_chat.drafts import (
    Confirmer,
    DraftBusy,
    DraftChanged,
    DraftNotFound,
)
from auto_ontology.retrieval.semantic_chat.tests.support import (
    FakeAsk,
    FakeClock,
    chat,
    draft,
    events,
    reply,
    result,
    wwi_system,
)
from auto_ontology.store import lease

ASKER = "meb10000"
PATH = "models/drafted/stock_value.yml"
QUESTION = "What is the value of the stock on hand?"
DELIVERED = "{{ Dimension('order__status') }} = 'Delivered'"


@pytest.fixture(autouse=True)
def no_drafts() -> Iterator[None]:
    """The drafts table is RonDB's, which no test's graph binding discards."""
    from auto_ontology.dal.session import store

    store().query_write(s.metric_drafts.delete())
    yield
    store().query_write(s.metric_drafts.delete())


def _no_wait() -> Any:
    return lease.held(drafts.LEASE, wait_seconds=0)


def _drafting(**fields: Any) -> Any:
    return reply(
        "no_metric_fits",
        metrics=[fields.get("name", "stock_value")],
        draft=draft(**fields),
        explanation="No metric sums stock times price.",
    )


def _offered(
    fake: FakeSemanticProject, *replies: Any, question: str = QUESTION
) -> dict[str, Any]:
    ask = FakeAsk(list(replies))
    found = events(
        chat(fake, ask, draft_turn=_no_wait),
        question,
        asker=ASKER,
        conversation_id="c0nversation",
    )
    return result(found)


def _confirmer(fake: FakeSemanticProject, **options: Any) -> Confirmer:
    the_chat = chat(fake, FakeAsk([]))
    return Confirmer(
        open_project=lambda: Project(fake),
        answer=the_chat.run_record,
        clock=options.pop("clock", FakeClock()),
        wait_seconds=0,
        **options,
    )


# ---------------------------------------------------------------------------
# In the chat turn
# ---------------------------------------------------------------------------


def test_a_draft_the_layer_accepts_is_offered_and_stored_pending_confirmation() -> None:
    fake, _ = wwi_system()

    answer = _offered(fake, _drafting())

    view = answer["draft"]
    assert (answer["state"], view["state"]) == ("pending_confirmation",) * 2
    assert view["words"] == (
        "Stock value (stock_value): the sum of stock_on_hand * unit_price over "
        "sales_products."
    )
    assert yaml.safe_load(view["definition"]) == {
        "metrics": [
            {
                "name": "stock_value",
                "label": "Stock value",
                "description": "The value of the stock on hand at unit price.",
                "type": "simple",
                "type_params": {
                    "expr": "stock_on_hand * unit_price",
                    "metric_aggregation_params": {
                        "semantic_model": "sales_products",
                        "agg": "sum",
                    },
                },
            }
        ]
    }
    assert view["hash"] == etag_of(view["definition"])
    [validated] = [c for c in fake.calls if c[0] == "validate"]
    assert validated[1] == [(PATH, view["definition"])]
    assert PATH not in fake.files, "an unconfirmed draft is never saved"
    stored = get_draft(view["id"])
    assert stored is not None
    assert (stored["asker"], stored["conversation_id"], stored["question"]) == (
        ASKER,
        "c0nversation",
        QUESTION,
    )
    assert stored["query"]["metrics"] == ["stock_value"]
    record = answer["semantic_query"]
    assert (record["kind"], record["sql"]) == ("draft", None)
    assert answer["sql_code"] == ""


def test_a_draft_that_reads_a_pii_column_is_refused_and_never_validated() -> None:
    fake, _ = wwi_system(pii=[("sales_customers", "name")])
    reading = dict(
        semantic_model="sales_customers",
        agg="count_distinct",
        expr="name",
        name="named_customers",
    )

    answer = _offered(
        fake,
        *[_drafting(**reading) for _ in range(REPAIRS + 1)],
        question="How many named customers are there?",
    )

    assert "draft" not in answer
    assert "sales_customers.name, which is tagged PII" in answer["response"]
    assert not [c for c in fake.calls if c[0] == "validate"]


def test_a_pii_key_may_be_counted_distinct_in_its_own_table() -> None:
    """Plan D46 revised for keys. The served customer_count counts the key
    already, so the draft is refused as that metric, not for personal data."""
    fake, _ = wwi_system(pii=[("sales_customers", "customer_id")])
    ask = FakeAsk(
        [
            _drafting(
                name="customers_with_accounts",
                semantic_model="sales_customers",
                agg="count_distinct",
                expr="customer_id",
            ),
            reply(metrics=["customer_count"]),
        ]
    )

    answer = result(
        events(
            chat(fake, ask, draft_turn=_no_wait),
            "How many customers have accounts?",
            asker=ASKER,
        )
    )

    assert "the listed metric customer_count computes this already" in ask.prompt(1)
    assert "tagged PII" not in ask.prompt(1)
    assert answer["semantic_query"]["request"]["metrics"] == ["customer_count"]


def test_a_draft_that_computes_a_listed_metric_is_refused_for_that_metric() -> None:
    """Asked for the revenue of delivered orders, a draft of the line
    amount, which total_line_amount computes, is refused for that metric:
    the plan is to query it with the status filter."""
    fake, _ = wwi_system()
    ask = FakeAsk(
        [
            _drafting(
                name="total_revenue",
                semantic_model="sales_order_lines",
                expr="quantity*unit_price",
                agg_time_dimension="order__order_date",
                filter=DELIVERED,
            ),
            reply(
                metrics=["total_line_amount"],
                filters=[("order__status", "=", '"Delivered"')],
            ),
        ]
    )

    answer = result(
        events(
            chat(fake, ask, draft_turn=_no_wait),
            "What was the total revenue of delivered orders?",
            asker=ASKER,
        )
    )

    assert "the listed metric total_line_amount computes this already" in ask.prompt(1)
    assert "draft" not in answer
    assert answer["semantic_query"]["request"]["metrics"] == ["total_line_amount"]
    assert not [c for c in fake.calls if c[0] == "validate"]


def test_a_draft_that_filters_by_a_personal_key_is_refused() -> None:
    fake, _ = wwi_system(pii=[("sales_customers", "customer_id")])
    filtering = dict(
        name="orders_of_one",
        semantic_model="sales_orders",
        agg="count",
        expr="order_id",
        filter="{{ Entity('customer') }} = 42",
    )

    answer = _offered(
        fake,
        *[_drafting(**filtering) for _ in range(REPAIRS + 1)],
        question="How many orders did customer 42 place?",
    )

    assert "draft" not in answer
    assert (
        "it filters or times by customer, which reads personal data"
        in (answer["response"])
    )
    assert not [c for c in fake.calls if c[0] == "validate"]


def test_a_ratio_of_a_metric_over_itself_is_refused_and_repaired_into_a_share() -> None:
    """A ratio's filter applies to numerator and denominator alike, so the
    share of delivered orders drafted as order_count over order_count where
    delivered is 1."""
    fake, _ = wwi_system()
    delivered = "{{ Dimension('order__status') }} = 'Delivered'"
    over_itself = _drafting(
        name="delivered_order_share",
        label="Delivered order share",
        type="ratio",
        semantic_model=None,
        agg=None,
        expr=None,
        numerator="order_count",
        denominator="order_count",
        filter=delivered,
    )
    share = _drafting(
        name="delivered_order_share",
        label="Delivered order share",
        semantic_model="sales_orders",
        agg="average",
        expr="CASE WHEN status = 'Delivered' THEN 1 ELSE 0 END",
    )
    ask = FakeAsk([over_itself, share])

    answer = result(
        events(
            chat(fake, ask, draft_turn=_no_wait),
            "What share of orders were delivered?",
            asker=ASKER,
        )
    )

    assert "order_count over itself is 1" in ask.prompt(1)
    assert answer["draft"]["words"] == (
        "Delivered order share (delivered_order_share): the average of CASE WHEN "
        "status = 'Delivered' THEN 1 ELSE 0 END over sales_orders."
    )
    assert len([c for c in fake.calls if c[0] == "validate"]) == 1


def test_a_draft_the_layer_refuses_is_repaired_with_its_issue() -> None:
    def check(files: Any) -> list[FakeIssue]:
        text = files.get(PATH, "")
        if "stock_on_hnd" in text:
            return [
                FakeIssue(
                    "ERROR",
                    "EXPR",
                    "unknown column stock_on_hnd",
                    PATH,
                    "metric:stock_value",
                )
            ]
        return []

    fake, _ = wwi_system(check=check)

    answer = _offered(fake, _drafting(expr="stock_on_hnd * unit_price"), _drafting())

    assert answer["draft"]["name"] == "stock_value"
    assert len([c for c in fake.calls if c[0] == "validate"]) == 2


def test_an_unsupported_draft_is_refused_since_its_queries_would_be() -> None:
    def check(files: Any) -> list[FakeIssue]:
        if PATH in files:
            return [
                FakeIssue(
                    "WARNING",
                    "UNSUPPORTED",
                    "not supported yet",
                    PATH,
                    "metric:stock_value",
                )
            ]
        return []

    fake, _ = wwi_system(check=check)

    answer = _offered(fake, *[_drafting() for _ in range(REPAIRS + 1)])

    assert "draft" not in answer
    assert "UNSUPPORTED" in answer["response"]


def test_a_busy_validation_is_tried_again_after_a_pause() -> None:
    fake, _ = wwi_system()
    validate = fake.validate
    busy = [FakeSemanticLayerError(429, "SEMANTIC_LAYER_VALIDATION_BUSY")] * 2

    def throttled(files: Any = None) -> Any:
        if busy:
            raise busy.pop()
        return validate(files)

    fake.validate = throttled  # type: ignore[method-assign]
    clock = FakeClock()
    ask = FakeAsk([_drafting()])
    found = events(
        chat(fake, ask, draft_turn=_no_wait, clock=clock), QUESTION, asker=ASKER
    )

    assert result(found)["draft"]["name"] == "stock_value"
    assert clock.slept == [2.0, 4.0]


def test_a_name_another_asker_waits_under_is_not_offered_twice() -> None:
    fake, _ = wwi_system()
    first = _offered(fake, _drafting())["draft"]

    second = _offered(fake, _drafting())

    assert (first["name"], second["draft"]["name"]) == ("stock_value", "stock_value_2")
    assert get_draft(second["draft"]["id"])["query"]["metrics"] == ["stock_value_2"]


def test_one_draft_at_a_time_a_second_is_told_to_ask_again() -> None:
    fake, _ = wwi_system()
    with lease.held(drafts.LEASE, holder="another draft"):
        answer = _offered(fake, *[_drafting() for _ in range(REPAIRS + 1)])

    assert "draft" not in answer
    assert "another drafted metric is being checked or added" in answer["response"]


def _refused_then(first: Any, *then: Any, pii: Any = (), question: str) -> Any:
    """The answer when the app refuses ``first`` and the model replies
    ``then`` to the repairs; and what the model was asked."""
    fake, _ = wwi_system(pii=pii)
    ask = FakeAsk([first, *then])
    answer = result(events(chat(fake, ask, draft_turn=_no_wait), question, asker=ASKER))
    assert not [c for c in fake.calls if c[0] == "validate"]
    return answer, ask


def test_a_draft_refused_for_personal_data_says_so_when_the_repair_gives_up() -> None:
    """When the app refuses a draft over customer names and the repair then
    answers from the ontology, the answer says why no metric was drafted."""
    answer, _ = _refused_then(
        _drafting(
            name="named_customers",
            semantic_model="sales_customers",
            agg="count_distinct",
            expr="name",
        ),
        reply("information", answer="Customer names cannot be counted here."),
        pii=[("sales_customers", "name")],
        question="How many distinct customer names are there?",
    )

    assert answer["semantic_query"]["kind"] == "refused"
    assert answer["response"] == (
        "No metric could be drafted for this question: it reads "
        "sales_customers.name, which is tagged PII; only the distinct count of a "
        "table's own key may read one."
    )


def test_a_draft_refused_for_its_aggregation_says_so_when_the_repair_gives_up() -> None:
    answer, ask = _refused_then(
        _drafting(
            name="median_line_quantity",
            semantic_model="sales_order_lines",
            agg="median",
            expr="quantity",
        ),
        reply("no_metric_fits", explanation="No metric gives a median."),
        question="What is the median quantity on an order line?",
    )

    why = (
        "a drafted metric aggregates with sum, count, count_distinct, min, max or "
        "average, not 'median'"
    )
    assert why in ask.prompt(1)
    assert answer["semantic_query"]["kind"] == "refused"
    assert answer["semantic_query"]["explanation"] == "No metric gives a median."
    assert answer["response"] == f"No metric could be drafted for this question: {why}."


def test_a_draft_refused_as_a_served_metric_says_so_when_the_repair_gives_up() -> None:
    answer, _ = _refused_then(
        _drafting(
            name="total_revenue",
            semantic_model="sales_order_lines",
            expr="quantity*unit_price",
            filter=DELIVERED,
        ),
        reply("no_dimension", missing="the status of an order"),
        question="What was the total revenue of delivered orders?",
    )

    assert answer["semantic_query"]["kind"] == "refused"
    assert answer["semantic_query"]["missing"] == "the status of an order"
    assert answer["response"] == (
        "No metric could be drafted for this question: the listed metric "
        "total_line_amount computes this already: query it, with the question's "
        "filters, instead of drafting one."
    )


def test_a_refused_draft_and_then_refused_queries_are_both_said() -> None:
    answer, _ = _refused_then(
        _drafting(
            name="total_revenue",
            semantic_model="sales_order_lines",
            expr="quantity*unit_price",
        ),
        *[reply(metrics=["revenue_total"]) for _ in range(REPAIRS)],
        question="What was the total revenue of delivered orders?",
    )

    assert answer["semantic_query"]["kind"] == "refused"
    assert answer["response"] == (
        "I could not write a query the semantic layer accepts for this question: "
        "the semantic project has no metric revenue_total. No metric could be "
        "drafted for this question: the listed metric total_line_amount computes "
        "this already: query it, with the question's filters, instead of drafting "
        "one."
    )


# ---------------------------------------------------------------------------
# The confirmation
# ---------------------------------------------------------------------------


@pytest.fixture
def offered() -> Iterator[tuple[FakeSemanticProject, dict[str, Any]]]:
    fake, _ = wwi_system()
    view = _offered(fake, _drafting())["draft"]
    fake.rows = lambda request: [{"stock_value": 1234.5}]
    yield fake, view


def test_a_confirmed_draft_is_saved_compiled_served_and_answers(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    confirmer = _confirmer(fake, mirror=lambda project, build: mirror(project, build))

    confirmed = confirmer.confirm(view["id"], view["hash"], ASKER)

    assert confirmed.moved
    assert confirmed.draft["state"] == s.METRIC_DRAFT_COMPLETED
    assert confirmed.draft["build_id"] == 101
    assert ("save_file", PATH, None) in fake.calls
    assert fake.files[PATH] == view["definition"]
    assert fake.current_build_id == 101
    answer = confirmed.answer
    assert answer is not None
    assert json.loads(answer["sql_response_from_db"][0]) == [{"stock_value": 1234.5}]
    assert answer["semantic_query"]["request"]["metrics"] == ["stock_value"]
    assert answer["sql_code"].startswith("SELECT /* fake plan */")
    drafted = {m["name"]: m for m in dal_metrics.fetch_metrics()}["stock_value"]
    assert drafted["origin"] == "drafted"


def test_a_repeated_confirmation_answers_as_the_first_ended(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    confirmer = _confirmer(fake)
    confirmer.confirm(view["id"], view["hash"], ASKER)
    saves = [c for c in fake.calls if c[0] in ("save_file", "compile")]

    again = confirmer.confirm(view["id"], view["hash"], ASKER)

    assert not again.moved
    assert again.draft["state"] == s.METRIC_DRAFT_COMPLETED
    assert again.answer is not None and again.answer["sql_code"]
    assert [c for c in fake.calls if c[0] in ("save_file", "compile")] == saves


def test_a_confirmation_that_stopped_after_the_save_resumes_from_the_file(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    from auto_ontology.dal.metric_drafts import move_draft

    fake, view = offered
    fake.files[PATH] = view["definition"]
    move_draft(
        view["id"],
        from_states=(s.METRIC_DRAFT_PENDING,),
        state=s.METRIC_DRAFT_CONFIRMING,
    )

    confirmed = _confirmer(fake).confirm(view["id"], view["hash"], ASKER)

    assert confirmed.draft["state"] == s.METRIC_DRAFT_COMPLETED
    assert not [c for c in fake.calls if c[0] == "save_file"]


def test_an_invalid_build_withdraws_the_file_whose_etag_is_the_saved_one(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    fake.check = lambda files: (
        [
            FakeIssue(
                "ERROR", "METRIC", "it breaks the build", PATH, "metric:stock_value"
            )
        ]
        if PATH in files
        else []
    )

    confirmed = _confirmer(fake).confirm(view["id"], view["hash"], ASKER)

    assert confirmed.draft["state"] == s.METRIC_DRAFT_FAILED
    message = confirmed.draft["message"]
    assert "build 101 is INVALID: ERROR METRIC" in message
    assert "it breaks the build" in message
    assert f"{PATH} was deleted again, build 102 is VALID" in message
    assert PATH not in fake.files
    assert ("delete_file", PATH, view["hash"]) in fake.calls
    assert confirmed.answer is None


def test_an_invalid_build_leaves_a_file_someone_changed_since_it_was_saved(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    fake.check = lambda files: (
        [FakeIssue("ERROR", "METRIC", "broken", PATH, "metric:stock_value")]
        if PATH in files
        else []
    )

    def edited() -> None:
        fake.files[PATH] = view["definition"] + "# a person's edit\n"

    fake.before_compile = edited

    confirmed = _confirmer(fake).confirm(view["id"], view["hash"], ASKER)

    assert confirmed.draft["state"] == s.METRIC_DRAFT_FAILED
    assert (
        "changed since it was saved and is left as it is" in confirmed.draft["message"]
    )
    assert PATH in fake.files
    assert not [c for c in fake.calls if c[0] == "delete_file"]


def test_a_pinned_project_leaves_the_build_for_a_data_owner_to_promote() -> None:
    fake, _ = wwi_system(mode="PINNED")
    view = _offered(fake, _drafting())["draft"]

    confirmed = _confirmer(fake).confirm(view["id"], view["hash"], ASKER)

    assert confirmed.draft["state"] == s.METRIC_DRAFT_PROMOTION
    assert confirmed.draft["build_id"] == 101
    assert "a Data owner promotes it" in confirmed.draft["message"]
    assert not [c for c in fake.calls if c[0] == "promote" and c[1] == 101]
    assert confirmed.answer is None


def test_follow_waits_until_the_gateway_serves_the_build_with_the_metric(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    clock = FakeClock()
    fake.served_after = 3

    confirmed = _confirmer(fake, clock=clock).confirm(view["id"], view["hash"], ASKER)

    assert confirmed.draft["state"] == s.METRIC_DRAFT_COMPLETED
    assert clock.slept == [drafts.POLL_SECONDS] * 3
    assert confirmed.answer is not None


def test_a_build_not_served_in_time_completes_without_an_answer(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    fake.served_after = 10_000

    confirmed = _confirmer(fake).confirm(view["id"], view["hash"], ASKER)

    assert confirmed.draft["state"] == s.METRIC_DRAFT_COMPLETED
    assert "was not served after 90 s" in confirmed.draft["message"]
    assert confirmed.answer is None


def test_one_confirmation_at_a_time(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    with lease.held(drafts.LEASE, holder="another draft"):
        with pytest.raises(DraftBusy):
            _confirmer(fake).confirm(view["id"], view["hash"], ASKER)

    assert get_draft(view["id"])["state"] == s.METRIC_DRAFT_PENDING


def test_only_the_asker_confirms_and_only_the_hash_shown(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    with pytest.raises(DraftNotFound):
        _confirmer(fake).confirm(view["id"], view["hash"], "someone_else")
    with pytest.raises(DraftChanged):
        _confirmer(fake).confirm(view["id"], "0" * 64, ASKER)
    with pytest.raises(DraftNotFound):
        _confirmer(fake).confirm("no-such-draft", view["hash"], ASKER)


def test_a_file_of_the_name_with_another_definition_fails_the_draft(
    offered: tuple[FakeSemanticProject, dict[str, Any]],
) -> None:
    fake, view = offered
    fake.files[PATH] = "metrics: []\n"

    confirmed = _confirmer(fake).confirm(view["id"], view["hash"], ASKER)

    assert confirmed.draft["state"] == s.METRIC_DRAFT_FAILED
    assert "exists with another definition" in confirmed.draft["message"]
    assert fake.files[PATH] == "metrics: []\n"
