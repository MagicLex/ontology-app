# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The wwi example documents in a project, with the feature store, the
files, the embedding model and the vision model faked: what the documents
job reads and writes, and what chat retrieves from."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from pathlib import Path

from auto_ontology.documents import scan
from auto_ontology.documents.scan import Reading
from auto_ontology.documents.store import DocumentStore
from auto_ontology.documents.tests.fakes import (
    Embedder,
    Feature,
    FeatureStore,
    Files,
    vector_count,
)
from auto_ontology.hopsworks.config import parse
from auto_ontology.hopsworks.tests.test_config import DOCUMENT
from auto_ontology.jobs.documents import DocumentsRun

FIXTURES = Path(__file__).parent / "fixtures" / "wwi"
ROOT = "Resources/wwi"
NOTICE = f"{ROOT}/notices/wwi_returns_notice.pdf"
POLICY = "Returns policy\nGoods may be returned within 30 days of delivery."


class Vision:
    model = "openai/gpt-5.4"

    def __init__(self, refuse: bool = False) -> None:
        self.sent = 0
        self.refuse = refuse

    def read(self, image: bytes) -> Reading:
        assert image.startswith(b"\x89PNG")
        self.sent += 1
        if self.refuse:
            raise scan.refusal(self.model, "the model does not read images.")
        return Reading(POLICY, self.model, 0.5)


class World:
    """The project's files, its feature store, and what each run used."""

    def __init__(self) -> None:
        self.files = Files()
        for path in sorted(FIXTURES.iterdir()):
            if path.suffix == ".yaml":
                continue
            target = (
                NOTICE if path.name.endswith("notice.pdf") else f"{ROOT}/{path.name}"
            )
            self.files.put(target, path.read_bytes())
        self.features = FeatureStore()
        self.embedder = Embedder()
        self.vision = Vision()

    def store(self) -> DocumentStore:
        return DocumentStore(
            self.features,
            system="sales-ontology",
            prefix="sales_ontology",
            dimension=16,
            feature=Feature,
            embedding_index=lambda name, dimension: {"name": name},
            count_vectors=vector_count,
        )

    def run(self, documents: list[dict], **kwargs):
        document = copy.deepcopy(DOCUMENT)
        document["documents"] = documents
        self.files.reads.clear()
        self.embedder.texts.clear()
        job = DocumentsRun(
            parse(document),
            self.files,
            self.store(),
            embed=self.embedder,
            vision=lambda: self.vision,
            now=lambda: datetime(2026, 12, 1, 15, tzinfo=UTC),
            **kwargs,
        )
        self.last = job
        return job.run()


ENTRIES = [
    {"path": ROOT, "kinds": ["glossary", "guide"]},
    {"path": f"{ROOT}/notices", "kinds": ["guide"], "scan": True},
]
