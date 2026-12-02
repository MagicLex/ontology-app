# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What compile writes back to the feature groups (plan D44).

A feature takes its column's description, which compile generated, a
document gave (HWORKS-3942 plan D5) or a person wrote in the app, else its
column attribute's; a feature group takes its table's description when a
document gave it, and otherwise the description of the Term its table
represents. Each is written over an
empty description, or over a text the app itself wrote there
(:func:`~auto_ontology.catalog.store.schemas.app_texts`), so a document's
description replaces a generated one in Hopsworks as it does in the graph;
any other text in Hopsworks is a person's, is never overwritten, and is
what ingest reads next time. What compile wrote is recorded on the table or
column (``written_description``). Hopsworks refuses the change of a feature
group that misses a mandatory tag; that one is logged and skipped.
"""

from __future__ import annotations

import logging
from typing import Any

from auto_ontology.hopsworks.mount import cut

logger = logging.getLogger(__name__)


def _over(current: str | None, text: str | None, ours: set[str]) -> str | None:
    """``text``, cut as Hopsworks keeps it, when it is to replace
    ``current``: an empty description, or one of ``ours`` it differs from;
    otherwise ``None``."""
    text = cut(text)
    if text is None or text == (current or ""):
        return None
    return text if not current or current in ours else None


def write_back(database_name: str, store: Any = None) -> tuple[int, int]:
    """Write the descriptions of the feature groups of ``database_name``
    and of their features where the graph's replace Hopsworks'; returns how
    many feature groups were changed and how many refused. Never raises."""
    from auto_ontology.catalog.store.schemas import (
        app_texts,
        feature_group_tables,
        hopsworks_descriptions,
        record_written,
    )
    from auto_ontology.dal.datasources import fetch_columns_for_table
    from auto_ontology.store import graph_schema

    written = refused = 0
    try:
        if store is None:
            from auto_ontology.hopsworks.feature_groups import configured_feature_store

            store = configured_feature_store()
        tables = feature_group_tables(database_name)
    except Exception:
        logger.exception("Could not read the feature groups to describe")
        return written, refused
    for table in tables:
        name, version = table["feature_group"], int(table["feature_group_version"])
        try:
            info = store.feature_group(name, version)
            if info is None:
                continue
            node, columns = hopsworks_descriptions(table["table_id"])
            if node is None:
                continue
            texts = {
                column["column_name"]: column.get("description")
                for column in (fetch_columns_for_table(table["table_id"]) or {}).get(
                    "columns"
                )
                or ()
            }
            features: dict[str, str] = {}
            column_ids: dict[str, str] = {}
            for feature in info.features:
                column = columns.get(feature.name)
                if column is None:
                    continue
                text = _over(
                    feature.description, texts.get(feature.name), app_texts(column)
                )
                if text is not None:
                    features[feature.name] = text
                    column_ids[column["id"]] = text
            if node["description_origin"] == "document":
                own = node["description"]
            else:
                terms = sorted((n, d) for n, d, _ in node["terms"] or () if d)
                own = terms[0][1] if terms else None
            description = _over(info.description, own, app_texts(node))
            if not features and not description:
                continue
            store.write_descriptions(name, version, description, features)
            record_written(graph_schema.COLUMN, column_ids)
            if description is not None:
                record_written(graph_schema.TABLE, {node["id"]: description})
            written += 1
        except Exception as err:
            refused += 1
            if "mandatory" in str(err).lower():
                logger.warning(
                    "%s misses a mandatory tag: its descriptions were not written",
                    name,
                )
            else:
                logger.exception("Could not write the descriptions of %s", name)
    if written or refused:
        logger.info(
            "Described %d feature group(s) in Hopsworks; %d refused", written, refused
        )
    return written, refused
