# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The analyses group's reads at the reference size, against a threshold.

Not collected with the suite: run it by naming the file, with the suite's
environment:

    uv run pytest auto_ontology/dal/tests/analyses_timing.py -s -p no:cacheprovider

The catalog is :mod:`.catalog_timing`'s: 3 databases of 500 tables of 23
columns with a Term on every fifth table. On it this adds 300 suggested
analyses, a third of them asked of the second database, and 100 acronyms.
Each read runs 20 times after one run that is not counted; the table prints
the median and the worst in milliseconds, and the test fails when a median is
over its threshold in :data:`THRESHOLDS_MS` (:mod:`.catalog_timing`).
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from auto_ontology.dal.tests import catalog_timing, support
from auto_ontology.store import cypher, graph_schema

Catalog = dict[str, list[dict[str, Any]]]


def _analyses(catalog: Catalog, seed: int = 11) -> Catalog:
    rng = random.Random(seed)

    def uid() -> str:
        return str(uuid.UUID(int=rng.getrandbits(128), version=4))

    databases = [database["name"] for database in catalog["databases"]]
    out: Catalog = {
        "analyses": [
            {
                "id": uid(),
                "name": f"timing analysis {n}",
                "description": "Why.",
                "origin": "suggested",
                "state": ("suggested", "certified", "rejected")[n % 3],
                "structured_query": {
                    "database": databases[n % len(databases)],
                    "metrics": [f"m{n}"],
                },
            }
            for n in range(300)
        ],
        "acronyms": [
            {"id": uid(), "name": f"TA{n}", "description": f"Timing {n}"}
            for n in range(100)
        ],
    }
    return out


def _load_relate(extra: Catalog) -> None:
    for label, key in (("CustomAnalysis", "analyses"), ("Acronym", "acronyms")):
        model = graph_schema.node(label)
        cypher.write_rows(
            f"UNWIND $rows AS row CREATE (n:{label}) SET n = row SET n += $prov",
            [model.created(row) for row in extra[key]],
        )


def _reads(catalog: Catalog, extra: Catalog) -> list[tuple[str, Callable[[], Any]]]:
    """``(name, call)`` for the group's reads."""
    from auto_ontology.dal import custom_analyses as ca
    from auto_ontology.dal import settings as ac

    database = catalog["databases"][1]["name"]
    analysis = extra["analyses"][10]
    suggestion = extra["analyses"][-1]
    return [
        ("list_custom_analyses (all)", lambda: ca.list_custom_analyses()),
        (
            "list_custom_analyses(page)",
            lambda: ca.list_custom_analyses(skip=40, limit=20),
        ),
        (
            "count_custom_analyses(search)",
            lambda: ca.count_custom_analyses(search="analysis 1"),
        ),
        (
            "find_analysis_by_name",
            lambda: ca.find_analysis_by_name(analysis["name"], None),
        ),
        ("custom_analysis_exists(db)", lambda: ca.custom_analysis_exists(database)),
        ("list_suggestions(db)", lambda: ca.list_suggestions(database)),
        ("get_suggestion", lambda: ca.get_suggestion(suggestion["id"])),
        ("list_acronyms (100)", ac.list_acronyms),
        ("find_acronym", lambda: ac.find_acronym("TA50")),
    ]


@pytest.fixture
def catalog() -> tuple[Catalog, Catalog]:
    from auto_ontology.infra.mysql import store_configured

    if not store_configured():
        pytest.skip("MYSQL_* not set")
    built = catalog_timing._catalog()
    return built, _analyses(built)


#: Milliseconds each read's median may take.
THRESHOLDS_MS: dict[str, float] = {
    "list_custom_analyses (all)": 26,
    "list_custom_analyses(page)": 22,
    "count_custom_analyses(search)": 26,
    "find_analysis_by_name": 5.0,
    "custom_analysis_exists(db)": 5.0,
    "list_suggestions(db)": 5.0,
    "get_suggestion": 5.0,
    "list_acronyms (100)": 5.0,
    "find_acronym": 5.0,
}


def test_analyses_reads_within_their_thresholds(
    catalog: tuple[Catalog, Catalog], tmp_path: Path
) -> None:
    built, extra = catalog
    with support.graph_job(tmp_path) as job:
        catalog_timing._load_relate(built)
        _load_relate(extra)
        support.settle(job)
        counts = support.graph_counts()
        timings = catalog_timing._time(_reads(built, extra))

    print(f"\nrelate store: {counts[0]} nodes, {counts[1]} relationships")
    over = support.over_thresholds("analyses reads", timings, THRESHOLDS_MS)
    assert not over, over
