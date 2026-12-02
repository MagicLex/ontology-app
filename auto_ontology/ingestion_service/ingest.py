# SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""One source's ingest: its feature groups into the catalog, personal data
detected in their columns, and the database's vectors brought up to date."""

from __future__ import annotations

import logging
import time
from typing import Any

from auto_ontology.catalog.feature_groups import ingest_schema
from auto_ontology.vectors import bound as bound_vectors
from auto_ontology.infra.feature_flags import is_pii_detection_enabled
from auto_ontology.ingestion_service.pii import run_pii_propagation
from auto_ontology.pii_detection.service import detect_and_tag_pii

logger = logging.getLogger("ingestion_service.ingest")


def _row_count(frame: Any) -> int:
    """Row count for a possibly-``None`` DataFrame.

    Kept defensive on purpose: this only feeds a log line, and a completion log
    that raises would turn a successful ingest into a failed one.
    """
    try:
        return 0 if frame is None else len(frame)
    except TypeError:
        return 0


def _run_pii_detection(columns_df: Any, database_name: str) -> None:
    """Enrich persisted columns without making catalog ingestion depend on it."""

    try:
        detect_and_tag_pii(columns_df)
    except Exception:
        logger.exception(
            "PII detection failed for database %s; catalog ingestion will "
            "continue. Unprocessed columns will be retried on the next ingest",
            database_name,
        )
    run_pii_propagation(database_name)


def run_feature_group_ingest(database_name: str, outcome: Any) -> None:
    """Write one source's feature groups, a
    :class:`~auto_ontology.hopsworks.sources_stage.SourceOutcome`, as its
    schema of ``database_name``, detect personal data in its columns, and
    bring the database's vectors up to date: a refresh embeds only what the
    catalog changed and deletes the vectors of what it no longer holds."""
    started = time.monotonic()
    logger.info("Data ingestion started for source %s", outcome.schema)
    tables_df, columns_df = ingest_schema(database_name, outcome)
    if is_pii_detection_enabled() and not columns_df.empty:
        _run_pii_detection(columns_df, database_name)
    vectors = bound_vectors.refresh_database(database_name)
    logger.info(
        "Data ingestion finished successfully for source %s: %d feature "
        "group(s), %d feature(s), %d vector(s) embedded in %.1fs",
        outcome.schema,
        _row_count(tables_df),
        _row_count(columns_df),
        vectors.embedded if vectors is not None else 0,
        time.monotonic() - started,
    )
