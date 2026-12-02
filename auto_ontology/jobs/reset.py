# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Rebuild the semantic layer.

``--semantic`` deletes the semantic layer (of one database with
``--database``, otherwise of all) with its vectors, then compiles it again.
A source ``ontology.yaml`` no longer names is removed by the ingest job.

The job publishes the graph and its vectors once (:mod:`.runtime`): it
deletes the semantic nodes, compiles, which brings the vectors up to date as
it goes, and publishes only when every database compiled and the vectors
were reconciled; otherwise both candidates are discarded, the previous layer
and its vectors stay, and the job fails.
"""

from __future__ import annotations

import argparse
import logging

from auto_ontology.dal import reset as dal_reset
from auto_ontology.documents import language
from auto_ontology.jobs.compile import compile_pass, finish_pass, written_language
from auto_ontology.jobs.runtime import JOB_LEASE_WAIT_SECONDS, Run, pipeline
from auto_ontology.semantic.entity_columns import remember_answered

logger = logging.getLogger(__name__)


def reset_semantic(run: Run, database_name: str | None) -> bool:
    """Delete the semantic layer of ``database_name``, or of every database,
    and compile it again; returns whether the compile succeeded.

    Nothing is published unless it did: see the module. Raises what the
    deletes, the compile and the run raise.
    """
    nodes = dal_reset.delete_semantic_graph(database_name)
    logger.info("Deleted %d semantic nodes; compiling again", nodes)
    result = compile_pass(run, publish_each=False)
    if result.succeeded:
        run.publish("the semantic layer compiled again")
        remember_answered(result.proposals)
    else:
        run.discard("the semantic reset")
    finish_pass(result, run)
    return result.succeeded


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="reset")
    # The one scope there is; the semantic layer's status reads it off a run.
    parser.add_argument("--semantic", action="store_true", required=True)
    parser.add_argument("--database")
    args = parser.parse_args(argv)
    with (
        language.writing(written_language()),
        pipeline("reset", JOB_LEASE_WAIT_SECONDS) as run,
    ):
        succeeded = reset_semantic(run, args.database)
    return 0 if succeeded else 1
