# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The ``pii`` keyword of the system's feature groups.

A feature group a column of which the ontology tags as personal data carries
the keyword; the ontology removes it again only when it set it, which
``configurations`` records per feature group
(:class:`~auto_ontology.hopsworks.mounting.StoredMarks`), and never touches a
keyword a person set.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from auto_ontology.hopsworks.mount import PII_KEYWORD, Mount

logger = logging.getLogger(__name__)


def keep_pii_keywords(
    database_name: str,
    outcomes: Iterable[Any],
    store: Any = None,
    marks: Any = None,
) -> None:
    """Keep the ``pii`` keyword of each feature group of ``outcomes`` in step
    with the tags of its table in ``database_name``. Never raises: a feature
    group whose keyword cannot be changed is logged and the others go on."""
    from auto_ontology.catalog.store.schemas import feature_group_tables
    from auto_ontology.dal.datasources import fetch_columns_for_table
    from auto_ontology.dal.pii import pii_tagged_column_ids

    groups = {(g.name, g.version) for outcome in outcomes for g in outcome.groups}
    if not groups:
        return
    try:
        if store is None:
            from auto_ontology.hopsworks.feature_groups import configured_feature_store

            store = configured_feature_store()
        if marks is None:
            from auto_ontology.hopsworks.mounting import StoredMarks

            marks = StoredMarks()
        tables = [
            table
            for table in feature_group_tables(database_name)
            if (table["feature_group"], table["feature_group_version"]) in groups
        ]
    except Exception:
        logger.exception("Could not read which feature groups hold personal data")
        return
    for table in tables:
        name, version = table["feature_group"], int(table["feature_group_version"])
        try:
            columns = (fetch_columns_for_table(table["table_id"]) or {}).get(
                "columns"
            ) or []
            tagged = bool(pii_tagged_column_ids([column["id"] for column in columns]))
            mount = Mount(name, version, False, {})
            ours = marks.ours(mount)
            if not (tagged or ours):
                continue
            keywords = store.keywords(name, version)
            present = PII_KEYWORD in keywords
            if tagged and not present:
                store.set_keywords(name, version, [*keywords, PII_KEYWORD])
                marks.record(mount, True)
            elif not tagged and present and ours:
                store.set_keywords(
                    name, version, [k for k in keywords if k != PII_KEYWORD]
                )
                marks.record(mount, False)
            elif not tagged and ours:
                marks.record(mount, False)
        except Exception:
            logger.exception("Could not keep the pii keyword of %s", name)
