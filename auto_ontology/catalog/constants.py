# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Catalog vocabulary — node labels, edge types, and property keys.

The semantic-tier counterparts live in :mod:`auto_ontology.semantic.constants`.
"""

from __future__ import annotations


class Labels:
    """Data-layer node labels."""

    DB = "Database"
    SCHEMA = "Schema"
    TABLE = "Table"
    COLUMN = "Column"
    CUSTOM_ANALYSIS = "CustomAnalysis"
    #: One question/answer pair from a chat transcript. Singular because it is
    #: the label on a *row*, as TABLE is -- the row is a turn, not a whole
    #: conversation. See :data:`auto_ontology.dal.schema.conversation`.
    CONVERSATION = "Conversation"

    LIST_OF_ALL = [
        DB,
        CUSTOM_ANALYSIS,
        SCHEMA,
        TABLE,
        COLUMN,
    ]


class TableTypes:
    """Canonical ``table_type`` values, in Postgres ``information_schema`` style."""

    VIEW = "view"
    MATERIALIZED_VIEW = "materialized view"
    BASE_TABLE = "base table"

    LIST_OF_ALL = [
        VIEW,
        MATERIALIZED_VIEW,
        BASE_TABLE,
    ]


class Edges:
    """Data-layer relationship types."""

    CONTAINS = "CONTAINS"
    FOREIGN_KEY = "FOREIGN_KEY"
