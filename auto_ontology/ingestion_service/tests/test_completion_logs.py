# SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The "finished successfully" lines must mean it, and only when it did.

These logs exist to answer one operational question from a pod log: did the
ingest actually complete? That is only worth anything if the line cannot
appear after a failure.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

#: The sources stage's outcome for a source: its schema is what is logged.
_OUTCOME = SimpleNamespace(schema="sales_mysql")


def _messages(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(record.getMessage() for record in caplog.records)


def _stub_rules(monkeypatch: pytest.MonkeyPatch, rules: Any = None) -> list[bool]:
    """Neutralise the rule replay, and report whether it ran.

    Stubbed like the compilation itself: it reads the rules out of Postgres,
    which these tests have no database for, and it is each caller's decision
    to replay them that is under test here rather than the rules' own
    behaviour. The returned list has an entry per call, so "the rules ran" and
    "the rules did not" are both checkable.
    """
    import auto_ontology.ingestion_service.rules as mod

    ran: list[bool] = []

    def _default() -> tuple[int, int]:
        ran.append(True)
        return 0, 0

    monkeypatch.setattr(mod, "reapply_rules", rules or _default)
    return ran


# --------------------------------------------------------------------------
# run_feature_group_ingest
# --------------------------------------------------------------------------


def _frames(tables: int, columns: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    return pd.DataFrame({"id": range(tables)}), pd.DataFrame({"id": range(columns)})


@pytest.fixture
def _stub_ingest(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralise everything the ingest touches except the logging."""
    import auto_ontology.ingestion_service.ingest as mod

    monkeypatch.setattr(mod, "ingest_schema", lambda database, outcome: _frames(3, 2))
    monkeypatch.setattr(mod, "is_pii_detection_enabled", lambda: True)
    monkeypatch.setattr(mod, "detect_and_tag_pii", lambda columns: None)
    monkeypatch.setattr(mod, "run_pii_propagation", lambda label: None)
    monkeypatch.setattr(mod.bound_vectors, "refresh_database", lambda name: None)


def _ingest() -> None:
    from auto_ontology.ingestion_service.ingest import run_feature_group_ingest

    run_feature_group_ingest("shop", _OUTCOME)


def test_the_ingest_logs_success_with_counts(
    _stub_ingest: None, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        _ingest()

    text = _messages(caplog)
    assert "Data ingestion started for source sales_mysql" in text
    assert "Data ingestion finished successfully for source sales_mysql" in text
    # The counts come from the catalog frames, not from the embed step.
    assert "3 feature group(s), 2 feature(s)" in text


def test_the_ingest_logs_no_success_when_the_write_raises(
    _stub_ingest: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import auto_ontology.ingestion_service.ingest as mod

    def _boom(database: str, outcome: Any) -> Any:
        raise RuntimeError("catalog write failed")

    monkeypatch.setattr(mod, "ingest_schema", _boom)

    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError):
        _ingest()

    assert "finished successfully" not in _messages(caplog)


def test_the_ingest_tags_persisted_columns_before_embedding(
    _stub_ingest: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import auto_ontology.ingestion_service.ingest as mod

    order: list[str] = []

    def ingest(_database: str, _outcome: Any) -> tuple[pd.DataFrame, pd.DataFrame]:
        order.append("catalog")
        return _frames(1, 1)

    def detect(_columns: Any) -> None:
        order.append("pii")

    def refresh_database(_name: str) -> None:
        order.append("embedding")

    def propagate(_label: str) -> None:
        order.append("propagate")

    monkeypatch.setattr(mod, "ingest_schema", ingest)
    monkeypatch.setattr(mod, "detect_and_tag_pii", detect)
    monkeypatch.setattr(mod, "run_pii_propagation", propagate)
    monkeypatch.setattr(mod.bound_vectors, "refresh_database", refresh_database)

    _ingest()

    assert order == ["catalog", "pii", "propagate", "embedding"]


def test_detection_failure_still_propagates_pii_to_attributes(
    _stub_ingest: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import auto_ontology.ingestion_service.ingest as mod

    propagated: list[str] = []

    def fail(_columns: Any) -> None:
        raise RuntimeError("classifier unavailable")

    monkeypatch.setattr(mod, "detect_and_tag_pii", fail)
    monkeypatch.setattr(mod, "run_pii_propagation", propagated.append)

    _ingest()

    assert propagated == ["shop"]


def test_propagation_failure_is_contained(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import auto_ontology.ingestion_service.pii as pii_mod

    def boom() -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(pii_mod, "propagate_pii_to_attributes", boom)

    with caplog.at_level(logging.INFO):
        pii_mod.run_pii_propagation("ingest")

    assert "could not propagate PII tags to attributes" in _messages(caplog)


def test_the_ingest_skips_pii_when_disabled(
    _stub_ingest: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import auto_ontology.ingestion_service.ingest as mod

    pii_runs: list[str] = []
    monkeypatch.setattr(mod, "is_pii_detection_enabled", lambda: False)
    monkeypatch.setattr(
        mod, "detect_and_tag_pii", lambda _columns: pii_runs.append("detect")
    )
    monkeypatch.setattr(
        mod, "run_pii_propagation", lambda _label: pii_runs.append("propagate")
    )

    with caplog.at_level(logging.INFO):
        _ingest()

    assert pii_runs == []
    assert "Data ingestion finished successfully for source sales_mysql" in (
        _messages(caplog)
    )


def test_pii_failure_does_not_fail_catalog_ingestion(
    _stub_ingest: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import auto_ontology.ingestion_service.ingest as mod

    def fail(_columns: Any) -> None:
        raise RuntimeError("classifier unavailable")

    monkeypatch.setattr(mod, "detect_and_tag_pii", fail)

    with caplog.at_level(logging.INFO):
        _ingest()

    text = _messages(caplog)
    assert "PII detection failed for database shop" in text
    assert "Unprocessed columns will be retried on the next ingest" in text
    assert "Data ingestion finished successfully for source sales_mysql" in text
