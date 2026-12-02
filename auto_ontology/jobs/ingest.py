# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Read the system's feature groups into the catalog and embed what changed.

First, before the job takes the writer's lease, the sources stage
(:mod:`auto_ontology.hopsworks.sources_stage`) makes every source of
``ontology.yaml``, or only ``--source <data source>`` (``feature_groups`` for
the picked ones), a set of feature groups: it finds or creates the data
source's Trino catalog, waits for it, and mounts its tables. Then, holding the
lease, ``ontology.yaml``'s switches are stored
(:func:`auto_ontology.infra.feature_flags.seed_from_config`), the sources it
no longer names are removed from the catalog, unless the run is for one
source, and each source whose stage succeeded is written as its own schema
of the feature store's database (:mod:`auto_ontology.catalog.feature_groups`).
A failure in one source does not stop the others and deletes nothing of it.
Afterwards the tagging rules are replayed and each feature group with a
column tagged as personal data carries the ``pii`` keyword. Then, when
semantic compilation is switched on, the compile job is started. The exit
code is non-zero when any source failed.

The job publishes the graph (:mod:`.runtime`) after the removals when there
were any, after each source that was ingested, and after the rules, each of
the last two only when it changed the graph or the vectors
(:func:`~auto_ontology.jobs.runtime.publish_changes`). A source that fails
is discarded, and the compile job starts only once the last publication was
accepted.
"""

from __future__ import annotations

import argparse
import logging
from typing import Any

from auto_ontology.jobs.runtime import (
    JOB_LEASE_WAIT_SECONDS,
    UNPUBLISHED,
    Run,
    pipeline,
    publish_changes,
)
from auto_ontology.store import changes

logger = logging.getLogger(__name__)


def prepare_sources(only: str | None = None) -> tuple[str, list[Any], list[str]]:
    """Run the sources stage for every source, or only ``only``; returns the
    feature store's name, which is the catalog's database, the outcome of each
    source that is ready, and the names of those that are not, each logged.
    Raises ``ValueError`` when ``ontology.yaml`` names no source ``only``."""
    from auto_ontology.hopsworks.config import load
    from auto_ontology.hopsworks.sources_stage import configured_stage

    stage = configured_stage()
    outcomes, failed = stage.run(load().sources, only)
    return stage.store.name, outcomes, failed


def ingest_sources(
    database_name: str, outcomes: list[Any], run: Run = UNPUBLISHED
) -> tuple[int, int]:
    """Write each source's feature groups as its schema of ``database_name``;
    returns (succeeded, failed).

    ``run`` publishes each source that is ingested and changed the graph or
    the vectors, and discards each one that fails part-way. Raises what
    :meth:`Run.publish` and :meth:`Run.discard` raise.
    """
    from auto_ontology.ingestion_service.ingest import run_feature_group_ingest

    succeeded = failed = 0
    for outcome in outcomes:
        start = changes.mark()
        try:
            run_feature_group_ingest(database_name, outcome)
        except Exception:
            logger.exception("Ingest of %s failed", outcome.schema)
            failed += 1
            run.discard(f"the ingest of {outcome.schema}")
            continue
        succeeded += 1
        publish_changes(run, f"the catalog of {outcome.schema}", start)
    return succeeded, failed


def _remove_unselected(database_name: str, selected: list[str], run: Run) -> None:
    """Remove the sources ``ontology.yaml`` no longer names. A failure is
    logged and discarded: the ingest goes on, and the next run tries again."""
    from auto_ontology.catalog.feature_groups import remove_unselected
    from auto_ontology.dal import reset as dal_reset

    try:
        removed = remove_unselected(database_name, selected)
        if not removed:
            return
        logger.info(
            "Removed the sources %s: %s", removed, dal_reset.delete_all_vectors(None)
        )
    except Exception:
        logger.exception("Could not remove the sources ontology.yaml no longer names")
        run.discard("the removal of the sources ontology.yaml no longer names")
        return
    run.publish(f"the removal of {', '.join(removed)}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ingest")
    parser.add_argument(
        "--source",
        help="ingest only this data source, or feature_groups for the picked ones",
    )
    args = parser.parse_args(argv)

    from auto_ontology.hopsworks.config import load
    from auto_ontology.hopsworks.pii_keyword import keep_pii_keywords
    from auto_ontology.infra.feature_flags import seed_from_config
    from auto_ontology.ingestion_service.config import is_semantic_compilation_enabled
    from auto_ontology.ingestion_service.rules import replay_rules

    config = load()
    # Before the lease: a wait for a new catalog must not hold the writer.
    database_name, outcomes, unready = prepare_sources(args.source)
    with pipeline("ingest", JOB_LEASE_WAIT_SECONDS) as run:
        seed_from_config(config)
        if args.source is None:
            # With the feature_groups entry a tables: all stands for, which
            # ontology.yaml does not name.
            named = {entry.schema for entry in config.sources}
            named |= {outcome.schema for outcome in outcomes} | set(unready)
            _remove_unselected(database_name, sorted(named), run)
        succeeded, failed = ingest_sources(database_name, outcomes, run)
        failed += len(unready)
        if succeeded:
            start = changes.mark()
            replay_rules("ingest")
            # After the rules, which can tag a column as personal data.
            keep_pii_keywords(database_name, outcomes)
            publish_changes(run, "the tagging rules", start)
    logger.info("Ingest finished: %d source(s) succeeded, %d failed", succeeded, failed)

    # After the lease is released, which the compile job takes in its own pod,
    # and after the last publication was accepted.
    from auto_ontology.hopsworks.jobs import start_pipeline_job

    if succeeded and is_semantic_compilation_enabled():
        try:
            start_pipeline_job("compile")
        except Exception:
            logger.exception("Could not start the compile job")
    return 1 if failed else 0
