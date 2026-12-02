# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The dashboard's tiles, in RonDB: what a row keeps, their order, and how a
refresh's outcome marks a tile current or not."""

from __future__ import annotations

import os
from typing import Any

import pytest

from auto_ontology.dal import dashboard
from auto_ontology.dal.types import new_id

REVENUE = {
    "metrics": ["total_line_amount"],
    "group_by": ["order__salesperson"],
    "where": [],
    "filters": [{"group_by": "order__status", "op": "=", "value": "Delivered"}],
    "having": [],
    "order_by": ["-total_line_amount"],
    "limit": 5,
    "time_range": {"start": "2025-01-01", "end": "2025-12-31"},
    "apply_group_by": True,
}
BARS = {
    "plot_type": "hbar",
    "title": "Revenue by salesperson",
    "x": "order__salesperson",
    "y": "total_line_amount",
    "hue": None,
    "y_format": "currency",
}


@pytest.fixture(autouse=True)
def require_store() -> None:
    if not os.environ.get("MYSQL_USER"):
        pytest.skip("MYSQL_* not set")
    from auto_ontology.dal import schema as s
    from auto_ontology.dal.session import store

    store().query_write(s.dashboard_tiles.delete())


def _add(title: str = "Who sold the most in 2025?", **fields: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "tile_id": new_id(),
        "title": title,
        "kind": "metric_query",
        "query": REVENUE,
        "chart": BARS,
        "conversation_id": new_id(),
        "message_id": new_id(),
        "created_by": "scientist",
        "result_file": "0000000000000001-" + new_id(),
    }
    values.update(fields)
    return dashboard.insert_tile(**values)


def test_a_tile_keeps_its_query_its_chart_and_where_it_came_from() -> None:
    added = _add()

    found = dashboard.get_tile(added["id"])

    assert found is not None
    assert (found["title"], found["kind"]) == (
        "Who sold the most in 2025?",
        "metric_query",
    )
    assert (found["query"], found["chart"]) == (REVENUE, BARS)
    assert found["created_by"] == "scientist"
    assert found["created_at"].tzinfo is not None
    assert (found["refresh_error"], found["refresh_failed_at"]) == (None, None)
    assert dashboard.tile_of_message(added["message_id"])["id"] == added["id"]
    assert dashboard.tile_of_message(new_id()) is None
    assert dashboard.get_tile(new_id()) is None


def test_tiles_are_listed_in_the_order_they_were_added_and_counted() -> None:
    first = _add("Orders per month")
    second = _add("Products low on stock", kind="listing", chart=None)

    listed = dashboard.list_tiles()

    assert [tile["id"] for tile in listed] == [first["id"], second["id"]]
    assert listed[1]["chart"] is None
    assert dashboard.count_tiles() == 2


def test_a_long_title_is_cut_to_what_the_row_holds() -> None:
    added = _add("How many orders " * 40)

    assert len(added["title"]) == 255


def test_a_refused_refresh_marks_the_tile_until_a_result_replaces_it() -> None:
    added = _add()

    assert dashboard.set_refresh_error(added["id"], "no metric total_line_amount")
    stale = dashboard.get_tile(added["id"])
    assert stale["refresh_error"] == "no metric total_line_amount"
    assert stale["refresh_failed_at"] is not None
    assert stale["result_file"] == added["result_file"], "the result stays"

    newer = "0000000000000002-" + new_id()
    assert dashboard.set_result(added["id"], newer)
    current = dashboard.get_tile(added["id"])
    assert current["result_file"] == newer
    assert (current["refresh_error"], current["refresh_failed_at"]) == (None, None)


def test_a_refresh_can_leave_a_tile_without_the_result_it_had() -> None:
    added = _add()

    assert dashboard.set_refresh_error(
        added["id"], "customer read personal data", keep_result=False
    )

    emptied = dashboard.get_tile(added["id"])
    assert emptied["result_file"] is None
    assert emptied["refresh_error"] == "customer read personal data"


def test_a_tile_is_renamed_and_deleted_and_a_missing_one_says_so() -> None:
    added = _add()
    missing = new_id()

    assert dashboard.rename_tile(added["id"], "Top sellers")["title"] == "Top sellers"
    assert dashboard.rename_tile(missing, "Top sellers") is None
    assert not dashboard.set_result(missing, "0000000000000003-" + new_id())
    assert not dashboard.set_refresh_error(missing, "gone")

    assert dashboard.delete_tile(added["id"])
    assert not dashboard.delete_tile(added["id"])
    assert dashboard.list_tiles() == []
