# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""A chart spec gives back the rows it draws, which is what a member was
shown of a charted result and what chat draws again from."""

from __future__ import annotations

import pandas as pd

from auto_ontology.retrieval.visualization.chart_specs import (
    build_chart_spec,
    shown_rows,
)
from auto_ontology.retrieval.visualization.prompts import PlotRecommendation

BY_STATUS = pd.DataFrame(
    {
        "order__status": ["Delivered", "Shipped", "Cancelled"],
        "order_count": [930, 300, 114],
    }
)
BY_MONTH_AND_STATUS = pd.DataFrame(
    {
        "metric_time__month": ["2025-01-01", "2025-01-01", "2025-02-01", "2025-02-01"],
        "order__status": ["Delivered", "Cancelled", "Delivered", "Cancelled"],
        "order_count": [31, 4, 42, 2],
    }
)


def test_a_chart_of_one_series_shows_its_axes_rows() -> None:
    spec = build_chart_spec(
        BY_STATUS,
        PlotRecommendation(
            plot_type="bar", title="Orders", x="order__status", y="order_count"
        ),
    )
    assert spec is not None

    assert shown_rows(spec) == (
        ["order__status", "order_count"],
        [
            {"order__status": "Delivered", "order_count": 930},
            {"order__status": "Shipped", "order_count": 300},
            {"order__status": "Cancelled", "order_count": 114},
        ],
    )


def test_a_chart_of_several_series_shows_a_row_per_point_and_series() -> None:
    columns = list(BY_MONTH_AND_STATUS.columns)
    spec = build_chart_spec(
        BY_MONTH_AND_STATUS,
        PlotRecommendation(
            plot_type="line",
            title="Orders",
            x="metric_time__month",
            y="order_count",
            hue="order__status",
        ),
    )
    assert spec is not None

    found = shown_rows(spec, columns)

    assert found is not None
    assert found[0] == ["metric_time__month", "order__status", "order_count"]
    assert sorted(
        found[1], key=lambda row: (row["metric_time__month"], row["order__status"])
    ) == [
        {
            "metric_time__month": "2025-01-01",
            "order__status": "Cancelled",
            "order_count": 4,
        },
        {
            "metric_time__month": "2025-01-01",
            "order__status": "Delivered",
            "order_count": 31,
        },
        {
            "metric_time__month": "2025-02-01",
            "order__status": "Cancelled",
            "order_count": 2,
        },
        {
            "metric_time__month": "2025-02-01",
            "order__status": "Delivered",
            "order_count": 42,
        },
    ]


def test_the_series_column_is_named_series_when_the_columns_do_not_say() -> None:
    spec = build_chart_spec(
        BY_MONTH_AND_STATUS,
        PlotRecommendation(
            plot_type="grouped-bar",
            title="Orders",
            x="metric_time__month",
            y="order_count",
            hue="order__status",
        ),
    )
    assert spec is not None

    found = shown_rows(spec)

    assert found is not None
    assert found[0] == ["metric_time__month", "series", "order_count"]


def test_a_kpi_card_shows_its_one_row_with_its_figures_as_numbers() -> None:
    frame = pd.DataFrame({"order__status": ["Delivered"], "order_count": [1234]})
    spec = build_chart_spec(frame, PlotRecommendation(plot_type="kpi", title="Orders"))
    assert spec is not None

    assert shown_rows(spec) == (
        ["order__status", "order_count"],
        [{"order__status": "Delivered", "order_count": 1234}],
    )


def test_no_spec_shows_no_rows() -> None:
    assert shown_rows({"title": "Nothing"}) is None
    assert (
        shown_rows({"type": "bar", "x": {"key": "a"}, "series": [], "data": []}) is None
    )
