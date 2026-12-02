# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""``GET /api/sources`` lists the sources the catalog holds. Nothing here adds
or removes one: ``ontology.yaml`` names them and the ingest job takes them
in."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from auto_ontology.server.sources import router as module


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(module.router, prefix="/api")
    return TestClient(app)


def test_the_sources_are_what_the_catalog_holds(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [
        {
            "database_name": "fs",
            "schema": "sales_mysql",
            "tables": 2,
            "source": {"data_source": "sales_mysql", "tables": "all", "database": None},
        }
    ]
    monkeypatch.setattr(module, "list_catalog_sources", lambda: rows)

    assert client.get("/api/sources").json() == rows


def test_a_source_is_neither_added_nor_removed_through_the_api(
    client: TestClient,
) -> None:
    assert client.post("/api/sources", json={"name": "sales_mysql"}).status_code == 405
    assert client.delete("/api/sources/sales_mysql").status_code == 404
