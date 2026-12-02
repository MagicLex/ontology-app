# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The Terms list's views through its route."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from auto_ontology.server.terms import router as terms_router


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    def page(**kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs)
        return {
            "terms": [
                {
                    "id": "t-wave",
                    "name": "Pick wave",
                    "description": "Orders picked together.",
                    "glossary": True,
                }
            ],
            "total": 1,
            "view_totals": {"glossary": 1, "data": 4},
            "column_attribute_counts": [],
            "metric_counts": [],
            "related_counts": [],
        }

    monkeypatch.setattr(terms_router.term_service, "list_terms_page", page)
    return seen


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(terms_router.router, prefix="/api")
    return TestClient(app)


def test_the_list_takes_a_view_and_says_what_each_holds(asked) -> None:
    response = _client().get("/api/terms", params={"view": "glossary"})

    assert response.status_code == 200
    body = response.json()
    assert body["view_totals"] == {"glossary": 1, "data": 4}
    assert body["terms"][0]["glossary"] is True
    assert asked[-1]["view"] == "glossary"
    _client().get("/api/terms")
    assert asked[-1]["view"] is None


def test_an_unknown_view_is_refused(asked) -> None:
    assert _client().get("/api/terms", params={"view": "tables"}).status_code == 422
    assert asked == []
