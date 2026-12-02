# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The ``pii`` keyword of the system's feature groups follows the tags."""

from __future__ import annotations

from dataclasses import dataclass, field

from auto_ontology.dal.tests.builders import Ontology
from auto_ontology.hopsworks.mount import Mount
from auto_ontology.hopsworks.pii_keyword import keep_pii_keywords
from auto_ontology.hopsworks.sources_stage import SourceOutcome
from auto_ontology.hopsworks.tests.fakes import STORE, FakeFeatureStore, cached_group


@dataclass
class _Marks:
    ours_of: dict[tuple[str, int], bool] = field(default_factory=dict)

    def ours(self, mount: Mount) -> bool:
        return self.ours_of.get((mount.name, mount.version), False)

    def record(self, mount: Mount, ours: bool) -> None:
        self.ours_of[(mount.name, mount.version)] = ours


def test_the_keyword_follows_the_tags_and_a_persons_keyword_stays() -> None:
    ontology = Ontology()
    schema = ontology.schema(ontology.database(STORE), "feature_groups")
    columns = {}
    for name in ("customers", "orders", "notes"):
        table = ontology.table(
            schema,
            name,
            feature_group=name,
            feature_group_version=1,
            feature_store=STORE,
        )
        columns[name] = ontology.column(table, "email")
    pii = ontology.tag("PII")
    ontology.label(pii, "column", columns["customers"])

    store = FakeFeatureStore()
    for name in ("customers", "orders", "notes"):
        store.add(cached_group(name))
    store.keywords_of[("notes", 1)] = ["pii"]
    store.keywords_of[("orders", 1)] = ["pii", "sales"]
    marks = _Marks({("orders", 1): True})
    outcome = SourceOutcome("feature_groups", {}, list(store.groups.values()))

    keep_pii_keywords(STORE, [outcome], store, marks)

    assert store.keywords_of == {
        ("customers", 1): ["pii"],
        ("orders", 1): ["sales"],
        ("notes", 1): ["pii"],
    }
    assert marks.ours_of == {("customers", 1): True, ("orders", 1): False}
