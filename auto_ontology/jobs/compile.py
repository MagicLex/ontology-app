# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Compile the semantic layer of every ingested database.

One pass compiles each database in turn (a failure in one does not stop the
others), reconciles the vectors with the graph, propagates PII tags to the new
attributes, replays the tagging rules, and proposes the columns of the
compiled databases that name entities
(:func:`auto_ontology.semantic.entity_columns.propose_entity_columns`). The
pass is recorded in ``semantic_compilation_history`` as it goes: its stage, and
the tables done of the database compiling. A pass is skipped
while semantic compilation is switched off in Settings, unless ``--force``.
After the pass, the system's semantic project is generated from the graph
and published to the Hopsworks semantic layer
(:func:`auto_ontology.hopsworks.semantic_publish.publish_compiled`, plan D40)
with the questions the ontology suggests as saved queries, and the graph
mirrors the build it serves
(:func:`auto_ontology.hopsworks.semantic_publish.mirror_served`, plan D41);
both log what they did and never change the job's outcome. Then the
descriptions of the compiled feature groups and their features are written
from the graph where they are empty or the app's own
(:func:`auto_ontology.hopsworks.descriptions.write_back`), the pass's
outcome is recorded, and the entities of the certified entity columns are
resolved (:func:`auto_ontology.jobs.resolve.run_after_compile`), neither of
which changes the outcome either. The exit code is non-zero when any
database failed. The descriptions compile writes are in the system's
language (:func:`written_language`).

The job publishes the graph (:mod:`.runtime`) after each database that
compiled, after the vectors, tagging and entity columns, after the
suggested questions and after the descriptions written back, each only
when it changed the graph or the vectors
(:func:`~auto_ontology.jobs.runtime.publish_changes`), and after the mirror
when it wrote anything; a database that fails is discarded, and the
recorded outcome names the last generation published.

``--publish-only`` compiles nothing and suggests nothing: it publishes the
semantic project again with the suggested questions members have not
rejected, which is how a certify or a reject in the app reaches the semantic
layer. It runs whether or not compilation is switched off, and publishes
nothing to the graph.
"""

from __future__ import annotations

import argparse
import logging
import time
from dataclasses import dataclass, field

from auto_ontology.dal.custom_analyses import list_suggestions
from auto_ontology.documents import language
from auto_ontology.hopsworks.descriptions import write_back
from auto_ontology.hopsworks.semantic_publish import mirror_served, publish_compiled
from auto_ontology.hopsworks.semantic_suggest import Suggester
from auto_ontology.ingestion_service.config import is_semantic_compilation_enabled
from auto_ontology.ingestion_service.history import (
    RUN_FAILED,
    RUN_SUCCEEDED,
    TableProgress,
    record_progress,
    record_run_finish,
    record_run_start,
)
from auto_ontology.ingestion_service.pii import run_pii_propagation
from auto_ontology.ingestion_service.rules import replay_rules
from auto_ontology.jobs import embed
from auto_ontology.jobs.resolve import run_after_compile as resolve_entities
from auto_ontology.jobs.runtime import (
    JOB_LEASE_WAIT_SECONDS,
    UNPUBLISHED,
    Run,
    pipeline,
    publish_changes,
)
from auto_ontology.semantic.compile import run_semantic_compilation
from auto_ontology.semantic.entity_columns import (
    ProposalReport,
    propose_entity_columns,
    remember_answered,
)
from auto_ontology.store import changes
from auto_ontology.vectors import bound as bound_vectors

logger = logging.getLogger(__name__)


@dataclass
class Pass:
    """One compilation pass, recorded as started and not yet as finished
    (:func:`finish_pass`)."""

    #: Its row in ``semantic_compilation_history``; ``None`` when there was
    #: nothing to compile or the row could not be written.
    run_id: int | None
    #: Whether every database compiled and the vectors were brought up to date.
    succeeded: bool
    compiled: list[str] = field(default_factory=list)
    #: The entity columns the pass proposed, for :func:`remember_answered`
    #: once they are published.
    proposals: ProposalReport = field(default_factory=ProposalReport)


def compile_pass(run: Run = UNPUBLISHED, *, publish_each: bool = True) -> Pass:
    """Run one compilation pass in ``run``.

    With ``publish_each``, ``run`` publishes each database that compiles,
    discards each one that fails, and publishes the stages after the
    databases, each when it changed the graph or the vectors. Without it the pass publishes nothing, for a caller that
    publishes the whole pass or none of it and then calls
    :func:`remember_answered` with the pass's ``proposals``; in a run that
    publishes, the pass then stops at the first database that fails, since
    nothing it did after could be published.

    The caller records the outcome with :func:`finish_pass` after its last
    publication. When the pass raises, it has recorded the pass as failed.
    """
    databases = embed.database_names()
    if not databases:
        logger.info("Nothing to compile: no source has been ingested yet")
        return Pass(None, True)
    result = Pass(record_run_start(), True)
    all_or_nothing = run.publishes and not publish_each
    started = time.monotonic()
    try:
        for index, database_name in enumerate(databases):
            stage = (
                f"compiling {database_name} (database {index + 1} of {len(databases)})"
            )
            record_progress(result.run_id, stage)
            start = changes.mark()
            try:
                tables = run_semantic_compilation(
                    database_name, on_progress=TableProgress(result.run_id, stage)
                )
            except Exception:
                result.succeeded = False
                logger.exception("Compilation failed for database %s", database_name)
                if all_or_nothing:
                    return result
                if publish_each:
                    run.discard(f"the compilation of {database_name}")
                continue
            logger.info("Compiled %d table(s) of %s", tables, database_name)
            result.compiled.append(database_name)
            if publish_each:
                publish_changes(run, f"the semantic layer of {database_name}", start)
        start = changes.mark()
        record_progress(result.run_id, "reconciling vectors")
        vectors = bound_vectors.reconcile()
        if vectors is not None and vectors.failed:
            result.succeeded = False
        record_progress(result.run_id, "tagging")
        run_pii_propagation("compile")
        replay_rules("compile")
        record_progress(result.run_id, "proposing entity columns")
        result.proposals = propose_entity_columns(result.compiled)
        if publish_each:
            publish_changes(run, "the vectors, tagging and entity columns", start)
            remember_answered(result.proposals)
    except BaseException:
        record_run_finish(result.run_id, RUN_FAILED)
        raise
    finally:
        logger.info(
            "Compilation pass %s over %d database(s) in %.1fs",
            "succeeded" if result.succeeded else "failed",
            len(databases),
            time.monotonic() - started,
        )
    return result


def finish_pass(result: Pass, run: Run) -> None:
    """Record ``result``'s outcome, and the generation ``run`` last
    published, which is what the outcome describes. Call it after the run's
    last publication of the pass. Never raises."""
    if run.generation is not None:
        record_progress(result.run_id, f"published as generation {run.generation}")
    record_run_finish(result.run_id, RUN_SUCCEEDED if result.succeeded else RUN_FAILED)


def suggested_databases() -> list[str]:
    """The databases that have suggested questions, in any state."""
    return sorted(
        {
            str(row["structured_query"]["database"])
            for row in list_suggestions()
            if row["structured_query"].get("database")
        }
    )


def written_language() -> str | None:
    """The language compile writes descriptions in: the system's
    (:func:`auto_ontology.documents.language.system_language`)."""
    from auto_ontology.hopsworks.config import load

    return language.system_language(load().language)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="compile")
    parser.add_argument(
        "--force", action="store_true", help="compile even when switched off"
    )
    parser.add_argument(
        "--publish-only",
        action="store_true",
        help="publish the suggested questions again, without compiling",
    )
    args = parser.parse_args(argv)
    with (
        language.writing(written_language()),
        pipeline("compile", JOB_LEASE_WAIT_SECONDS) as run,
    ):
        if args.publish_only:
            publish_compiled(suggested_databases(), suggester=Suggester(generate=False))
            succeeded = True
        elif not args.force and not is_semantic_compilation_enabled():
            logger.info("Semantic compilation is switched off in Settings; skipping")
            return 0
        else:
            result = compile_pass(run)
            try:
                start = changes.mark()
                project = publish_compiled(result.compiled, suggester=Suggester())
                publish_changes(run, "the suggested questions", start)
                if project is not None and mirror_served(project):
                    run.publish("the mirror of the served build")
                start = changes.mark()
                for database_name in result.compiled:
                    write_back(database_name)
                publish_changes(run, "the descriptions written to Hopsworks", start)
            except BaseException:
                record_run_finish(result.run_id, RUN_FAILED)
                raise
            finish_pass(result, run)
            resolve_entities()
            succeeded = result.succeeded
    return 0 if succeeded else 1
