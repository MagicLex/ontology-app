# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Auto Ontology data access layer, organised by topic.

The ontology is a relate graph store (:mod:`auto_ontology.store`), which the
domain modules below reach through :mod:`auto_ontology.store.context` and
:mod:`auto_ontology.store.cypher` only (``README.md`` says how to write one);
RonDB keeps the operational tables. Each module is the single source of truth
for a domain:
  datasources       - Database / Schema / Table / Column catalog, and the
                      sources of ontology.yaml it was ingested from
  terms             - Term CRUD and synonym reads (semantic compilation)
  attributes        - ColumnAttribute, SEMANTIC_FK, join path traversal
  custom_analyses   - CustomAnalysis, the suggested questions
  reset             - Deleting a database's catalog/semantic rows and embeddings
  exploration       - The data- and semantic-layer Exploration graphs
  metrics           - The served build of the semantic project, mirrored
  metric_drafts     - Metrics chat drafted, waiting for their asker
  dashboard         - The dashboard's tiles: chat answers saved to be refreshed
  search            - Substring global search across catalog and semantic rows
  settings          - Configuration flags, acronyms and custom prompts
  users             - Zone-scope helpers. Accounts are Hopsworks project members.
  groups            - User groups and their membership; a membership stores a
                      Hopsworks username with no foreign key.

  entity_columns    - Which columns name entities of which Term (``NAMES``)
  owners            - Which node an edit is about, and its owner id
  pii               - The ``PII`` tag carried onto attributes, values withheld
  rules             - Saved searches and the tags they apply
  tags              - Tags and the objects they label
  term_families     - Families of Terms, one per schema version
  zones             - Named grants of databases, schemas and tables

The operational tables are RonDB's: ``schema`` holds their SQLAlchemy Core
metadata, ``session`` the pooled engine, ``ops`` the write idioms MySQL lacks
(``RETURNING``, targeted upserts), ``migrations`` the recorded schema steps and
``schema_version`` the check of them; ``settings`` keeps its configurations
and prompts there, and lists the questions' analytics from the chat files
(:mod:`auto_ontology.infra.chat_files`).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def close_store() -> None:
    """Release every connection the DAL holds. Idempotent.

    The public shutdown hook, so callers do not reach into driver internals.
    Deferred import keeps importing :mod:`auto_ontology.dal` cheap and leaves this module
    with no import-time dependency on SQLAlchemy.

    One connection to release: the pooled engine. ``dispose_engine`` is already
    idempotent and already swallows its own failures, so there is nothing left
    for this function to add beyond being the name callers know.
    """
    from auto_ontology.dal.session import dispose_engine

    dispose_engine()
