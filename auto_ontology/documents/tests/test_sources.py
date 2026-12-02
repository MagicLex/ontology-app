# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Which files belong to which entry, and which changed."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from auto_ontology.documents.sources import (
    SPLIT_VERSION,
    FileInfo,
    covered,
    decide,
    entry_of,
    owned,
    relative,
    sha256,
)
from auto_ontology.documents.store import DocumentRow
from auto_ontology.documents.tests.fakes import Files
from auto_ontology.hopsworks.config import DocumentsEntry

WHEN = datetime(2026, 12, 1, tzinfo=UTC)


def _info(path: str, size: int = 10) -> FileInfo:
    return FileInfo(path, size, WHEN)


def test_the_most_specific_entry_wins_and_patterns_select_files() -> None:
    handbooks = DocumentsEntry(
        "Resources/docs", ("guide",), include=("*.pdf", "*.md"), exclude=("drafts/*",)
    )
    codes = DocumentsEntry("Resources/docs/codes", ("glossary",))
    one = DocumentsEntry("Resources/docs/codes/old.xlsx", ("guide", "glossary"))
    files = [
        _info("Resources/docs/a.pdf"),
        _info("Resources/docs/drafts/b.pdf"),
        _info("Resources/docs/notes.docx"),
        _info("Resources/docs/sub/c.md"),
        _info("Resources/docs/codes/list.xlsx"),
        _info("Resources/docs/codes/old.xlsx"),
        _info("Resources/docs/codes/image.png"),
    ]
    found = covered(
        [
            (handbooks, files),
            (codes, files[4:]),
            (one, files[5:6]),
        ]
    )
    assert {path: entry.path for path, (_, entry) in found.items()} == {
        "Resources/docs/a.pdf": "Resources/docs",
        "Resources/docs/sub/c.md": "Resources/docs",
        "Resources/docs/codes/list.xlsx": "Resources/docs/codes",
        "Resources/docs/codes/old.xlsx": "Resources/docs/codes/old.xlsx",
    }
    assert owned("Resources/docs/x.pdf", [codes, handbooks])
    assert not owned("Resources/docsets/x.pdf", [handbooks])
    entries = [handbooks, codes, one]
    for path, (_, entry) in found.items():
        assert entry_of(path, entries) == entry
    assert entry_of("Resources/docs/drafts/b.pdf", entries) is None
    assert entry_of("Resources/docsets/x.pdf", entries) is None


def test_a_path_from_the_dataset_api_is_made_project_relative() -> None:
    assert relative("/Projects/sales/Resources/docs/a.pdf", "sales") == (
        "Resources/docs/a.pdf"
    )
    assert relative("hdfs://namenode:8020/Projects/sales/Resources/a.pdf", "sales") == (
        "Resources/a.pdf"
    )
    assert relative("Resources/a.pdf", "sales") == "Resources/a.pdf"


def _row(info: FileInfo, data: bytes, **kwargs) -> DocumentRow:
    values = {
        "document_id": "d" * 32,
        "path": info.path,
        "name": "a.pdf",
        "kinds": "guide",
        "format": "pdf",
        "language": "",
        "content_hash": sha256(data),
        "source_hash": "",
        "size_bytes": info.size,
        "modified_at": info.modified,
        "pages": 1,
        "pages_without_text": 0,
        "pages_scanned": 0,
        "pages_failed": 0,
        "passages": 1,
        "status": "read",
        "error": "",
        "split_version": SPLIT_VERSION,
        "read_at": WHEN,
    }
    return DocumentRow(**{**values, **kwargs})


def test_an_unchanged_listing_is_not_downloaded() -> None:
    files = Files()
    files.put("Resources/docs/a.pdf", b"one", WHEN)
    (info,) = files.list("Resources/docs")
    row = _row(info, b"one")
    assert decide(info, row, files).action == "unchanged"
    assert files.reads == []


def test_a_touched_file_with_the_same_bytes_is_unchanged_after_one_read() -> None:
    files = Files()
    files.put("Resources/docs/a.pdf", b"one", datetime(2026, 12, 2, tzinfo=UTC))
    (info,) = files.list("Resources/docs")
    row = _row(info, b"one", modified_at=WHEN)
    decision = decide(info, row, files)
    assert (decision.action, decision.content_hash) == ("unchanged", sha256(b"one"))
    assert files.reads == ["Resources/docs/a.pdf"]


def test_new_changed_and_older_split_files_are_read() -> None:
    files = Files()
    files.put("Resources/docs/a.pdf", b"two", WHEN)
    (info,) = files.list("Resources/docs")
    assert decide(info, None, files).action == "read"
    assert decide(info, _row(info, b"one", size_bytes=99), files).action == "read"
    older = _row(info, b"two", split_version=SPLIT_VERSION - 1)
    assert decide(info, older, files).action == "read"


def test_a_sync_index_hash_decides_without_a_download() -> None:
    files = Files()
    files.put("Resources/sp/a.pdf", b"one", datetime(2026, 12, 3, tzinfo=UTC))
    (info,) = files.list("Resources/sp")
    row = _row(info, b"one", source_hash="qx1", modified_at=WHEN)
    assert decide(info, row, files, index_hash="qx1").action == "unchanged"
    assert files.reads == []
    assert decide(info, row, files, index_hash="qx2").action == "unchanged"
    assert files.reads == ["Resources/sp/a.pdf"]
    changed = replace(row, content_hash="other")
    assert decide(info, changed, files, index_hash="qx2").action == "read"
