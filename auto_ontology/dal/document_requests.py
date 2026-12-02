# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""What an owner asked of the system's documents (HWORKS-3942 plan D11,
D12), in RonDB's ``document_requests``, which the documents job reads on
its next run: a scan of one document's pages without text, and the kinds
one document is read as, in place of its ``documents`` entry's.

A scan asked for stays asked for until the job leaves the document with no
page due (:func:`scans_done`); asking again changes nothing a scan has
done, since the ledger never sends a scanned page twice. The kinds stay
the document's until an owner sets others, or none, which gives it its
entry's again.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import select

from auto_ontology.dal import ops
from auto_ontology.dal import schema as s
from auto_ontology.dal.session import store
from auto_ontology.dal.types import utcnow
from auto_ontology.store import _db

_TABLE = s.document_requests


def requests() -> dict[str, dict[str, Any]]:
    """Every document's requests, by document id: ``path``, ``scan`` (a
    scan is asked for), ``scan_requested_by`` and ``_at``, ``kinds`` (the
    owner's, ``None`` for its entry's), ``kinds_set_by`` and ``_at``."""
    rows = store().query_read(select(*_TABLE.c))
    return {row["document_id"]: dict(row) for row in rows}


def ask_scan(document_id: str, path: str, *, by: str | None) -> dict[str, Any]:
    """Ask, as ``by``, for a scan of the document's pages without text;
    returns its requests."""
    now = utcnow()
    ops.upsert(
        _TABLE,
        {
            "document_id": document_id,
            "path": path,
            "scan": True,
            "scan_requested_by": by,
            "scan_requested_at": now,
        },
        key=["document_id"],
        set_=lambda new: {
            "path": new.path,
            "scan": True,
            "scan_requested_by": new.scan_requested_by,
            "scan_requested_at": new.scan_requested_at,
            "updated_at": now,
        },
    )
    return requests()[document_id]


def set_kinds(
    document_id: str, path: str, kinds: Sequence[str] | None, *, by: str | None
) -> dict[str, Any]:
    """Read the document, from the next run on, as ``kinds``, set by
    ``by``; ``None`` gives it its entry's kinds again. Returns its
    requests."""
    now = utcnow()
    values = {
        "document_id": document_id,
        "path": path,
        "kinds": list(kinds) if kinds is not None else None,
        "kinds_set_by": by if kinds is not None else None,
        "kinds_set_at": now if kinds is not None else None,
    }
    ops.upsert(
        _TABLE,
        values,
        key=["document_id"],
        set_=lambda new: {
            "path": new.path,
            "kinds": new.kinds,
            "kinds_set_by": new.kinds_set_by,
            "kinds_set_at": new.kinds_set_at,
            "updated_at": now,
        },
    )
    return requests()[document_id]


def scans_done(document_ids: Iterable[str]) -> int:
    """Mark the scans asked for of ``document_ids`` done; returns how many
    were asked for."""
    ids = sorted(set(document_ids))
    if not ids:
        return 0
    return _db.changed(
        _TABLE.update()
        .where(_TABLE.c.document_id.in_(ids), _TABLE.c.scan.is_(True))
        .values(scan=False, updated_at=utcnow())
    )
