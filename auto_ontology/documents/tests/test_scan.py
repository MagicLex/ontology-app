# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The scan ledger, and the vision model's request and refusals."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from pathlib import Path

import pytest

from auto_ontology.documents import scan
from auto_ontology.documents.model import UnreadPage
from auto_ontology.documents.scan import (
    FAILED,
    SCANNED,
    SKIPPED,
    Budget,
    PageRecord,
    Reading,
    VisionReader,
    VisionRefused,
    due,
    reconcile,
    scan_pages,
)

FIXTURES = Path(__file__).parent / "fixtures" / "wwi"
DOC = "d" * 32


class _Reader:
    """Reads every page as ``text of page <n>``, failing the pages in
    ``failing`` and refusing images when ``refuse`` is set."""

    model = "openai/gpt-5.4"

    def __init__(self, failing: set[int] = frozenset(), refuse: bool = False) -> None:
        self.sent: list[int] = []
        self.failing = failing
        self.refuse = refuse

    def read(self, image: bytes) -> Reading:
        page = int(image.decode())
        self.sent.append(page)
        if self.refuse:
            raise scan.refusal(self.model, "the model does not read images.")
        if page in self.failing:
            raise TimeoutError("the gateway timed out")
        return Reading(f"text of page {page}", self.model, 0.1)


def _render(data: bytes, page: int) -> bytes:
    return str(page).encode()


def _scan(records, reader, pages: int = 100):
    return scan_pages(
        b"%PDF",
        records,
        reader,
        Budget(pages),
        now=lambda: datetime(2026, 12, 1, tzinfo=UTC),
        render_page=_render,
    )


def _unread(*pages: tuple[int, str]) -> list[UnreadPage]:
    return [UnreadPage(number, page_hash) for number, page_hash in pages]


def test_a_scanned_page_is_never_sent_again_while_unchanged() -> None:
    records = reconcile(DOC, _unread((2, "a"), (5, "b")), [])
    reader = _Reader()
    first = _scan(records, reader)
    assert first.texts == {2: "text of page 2", 5: "text of page 5"}
    assert [r.state for r in first.records] == [SCANNED, SCANNED]

    again = _scan(first.records, reader)
    assert again.texts == {}

    # A new version: a page inserted before both, page b unchanged.
    moved = reconcile(DOC, _unread((1, "new"), (3, "a2"), (6, "b")), first.records)
    assert [(r.page, r.page_hash, r.state) for r in moved] == [
        (1, "new", SKIPPED),
        (3, "a2", SKIPPED),
        (6, "b", SCANNED),
    ]
    reader.sent.clear()
    _scan(moved, reader)
    assert reader.sent == [1, 3]


def test_a_failed_page_is_tried_three_times_in_all() -> None:
    records = reconcile(DOC, _unread((1, "a")), [])
    reader = _Reader(failing={1})
    for attempt in range(1, 4):
        records = _scan(records, reader).records
        assert (records[0].state, records[0].attempts) == (FAILED, attempt)
        assert "timed out" in records[0].error
    assert due(records) == []
    assert reader.sent == [1, 1, 1]


def test_the_budget_stops_the_scan_and_the_next_run_goes_on() -> None:
    records = reconcile(DOC, _unread(*((n, str(n)) for n in range(1, 6))), [])
    reader = _Reader()
    first = _scan(records, reader, pages=2)
    assert sorted(first.texts) == [1, 2]
    second = _scan(first.records, reader, pages=10)
    assert sorted(second.texts) == [3, 4, 5]


def test_a_refusal_of_images_leaves_every_page_as_it_was() -> None:
    records = reconcile(DOC, _unread((1, "a"), (2, "b")), [])
    budget = Budget(5)
    outcome = scan_pages(
        b"", records, _Reader(refuse=True), budget, render_page=_render
    )
    assert isinstance(outcome.refused, VisionRefused)
    assert "llm.vision_model" in str(outcome.refused)
    assert outcome.records == records
    assert budget.pages == 5


def test_a_page_that_left_the_document_leaves_the_ledger() -> None:
    stored = [
        PageRecord(DOC, 1, "a", SCANNED),
        PageRecord(DOC, 2, "b", FAILED, attempts=1),
    ]
    assert [r.page_hash for r in reconcile(DOC, _unread((1, "b")), stored)] == ["b"]


class _Response:
    content = "Returns policy\nGoods may be returned within 30 days of delivery."
    usage_metadata = {"input_tokens": 1205, "output_tokens": 40}


class _Refusal(Exception):
    status_code = 400


def test_a_page_is_sent_as_an_instruction_and_a_png_data_url() -> None:
    image = scan.render((FIXTURES / "wwi_returns_notice.pdf").read_bytes(), 2)
    assert image.startswith(b"\x89PNG\r\n\x1a\n")
    sent = []

    def invoke(client, messages):
        sent.append(messages)
        return _Response()

    reading = VisionReader(object(), "openai/gpt-5.4", invoke=invoke).read(image)
    assert reading.text.startswith("Returns policy")
    assert (reading.input_tokens, reading.output_tokens) == (1205, 40)
    (message,) = sent[0]
    text, picture = message.content
    assert text == {"type": "text", "text": scan.PROMPT}
    url = picture["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == image


class _Busy(Exception):
    status_code = 503


class _NotServed(Exception):
    status_code = 403


@pytest.mark.parametrize(
    "error, refused",
    [
        (_Refusal("image_url is only supported by certain models."), True),
        (_Refusal("Model e5 is not a multimodal model"), True),
        (_NotServed("You are not allowed to sample from this model"), True),
        (_Busy("upstream connect error"), False),
        (TimeoutError("image upload timed out"), False),
    ],
)
def test_only_a_refusal_of_the_request_names_the_vision_model(
    error: Exception, refused: bool
) -> None:
    def invoke(client, messages):
        raise error

    reader = VisionReader(object(), "local-llm", invoke=invoke)
    if refused:
        with pytest.raises(VisionRefused) as refusal:
            reader.read(b"png")
        assert "this model does not read images" in str(refusal.value)
        assert "Set llm.vision_model" in str(refusal.value)
    else:
        with pytest.raises(type(error)):
            reader.read(b"png")
