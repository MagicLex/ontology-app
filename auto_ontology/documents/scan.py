# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Pages without a text layer, read by a vision model (HWORKS-3942 plan
D12).

Such a page is skipped unless its document's entry says ``scan: true`` or a
scan of the document is asked for. The ledger holds one
:class:`PageRecord` per page without text: ``skipped``, ``scanned`` or
``failed``, keyed by the document and the page, and carrying the page's hash
(:func:`~auto_ontology.documents.reader.page_hash`). When a document
changes, :func:`reconcile` carries each record over to the page of the new
version that has its hash, wherever the page moved, so a page that was
scanned is never sent again while it is unchanged: not on a rerun, not when
the file changes elsewhere, not when a scan is asked for again. A failed
page is tried again by the next run that scans, up to :data:`ATTEMPTS`
times in all. Turning ``scan`` off keeps what was scanned.

:class:`VisionReader` renders a page with pypdfium2 and asks the model the
strong role's endpoint serves as ``llm.vision_model`` to transcribe it,
through the app's LLM client. Nothing tells beforehand which model takes
images: a model whose provider refuses the request raises
:class:`VisionRefused`, whose message names ``llm.vision_model``; the run
then scans nothing more and its pages stay skipped.
"""

from __future__ import annotations

import base64
import logging
import struct
import time
import zlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from auto_ontology.documents.model import UnreadPage

logger = logging.getLogger(__name__)

SKIPPED = "skipped"
SCANNED = "scanned"
FAILED = "failed"
#: Times a page is sent before it stays failed.
ATTEMPTS = 3
#: Pixels per PDF point when a page is rendered for the model: 150 dots per
#: inch, at which an A4 page is 1240 by 1754 pixels (HWORKS-3942 P0, H13).
SCALE = 150 / 72
#: Most tokens of one page's transcription.
MAX_TOKENS = 4096

PROMPT = (
    "Transcribe all the text on this page exactly as it is written, in its "
    "own language and in reading order. Keep headings, lists and line breaks; "
    "write a table as a Markdown table. Do not translate, correct, summarise "
    "or describe anything. If the page has no text, answer with nothing."
)


class VisionRefused(RuntimeError):
    """No model that reads images is configured; the message says what to
    set."""


@dataclass(frozen=True)
class PageRecord:
    """A ledger row: a page without text of one document."""

    document_id: str
    page: int
    page_hash: str
    state: str = SKIPPED
    model: str = ""
    scanned_at: datetime | None = None
    characters: int = 0
    attempts: int = 0
    error: str = ""


def reconcile(
    document_id: str, unread: Iterable[UnreadPage], stored: Iterable[PageRecord]
) -> list[PageRecord]:
    """The ledger of a document version whose pages without text are
    ``unread``: each page keeps the record of the stored page with its hash,
    renumbered; a page with a new hash starts skipped. Records of pages the
    version no longer has are not returned."""
    by_hash: dict[str, PageRecord] = {}
    for record in stored:
        kept = by_hash.get(record.page_hash)
        if kept is None or _rank(record) > _rank(kept):
            by_hash[record.page_hash] = record
    records = []
    for page in unread:
        before = by_hash.get(page.page_hash)
        if before is None:
            records.append(PageRecord(document_id, page.number, page.page_hash))
        else:
            records.append(replace(before, document_id=document_id, page=page.number))
    return records


def _rank(record: PageRecord) -> int:
    return {SCANNED: 2, FAILED: 1}.get(record.state, 0)


def due(records: Iterable[PageRecord]) -> list[PageRecord]:
    """The records a run that scans sends: skipped pages, and failed ones
    tried fewer than :data:`ATTEMPTS` times, in page order."""
    return sorted(
        (
            record
            for record in records
            if record.state == SKIPPED
            or (record.state == FAILED and record.attempts < ATTEMPTS)
        ),
        key=lambda record: record.page,
    )


# region Rendering


def png(grey: Any) -> bytes:
    """A two-dimensional ``uint8`` array as a greyscale PNG."""
    import numpy as np

    height, width = grey.shape
    rows = np.hstack([np.zeros((height, 1), dtype=np.uint8), grey])

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows.tobytes(), 6))
        + chunk(b"IEND", b"")
    )


def render(data: bytes, page: int, *, scale: float = SCALE) -> bytes:
    """Page ``page`` (1-based) of the PDF ``data`` as a greyscale PNG."""
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(data)
    try:
        bitmap = document[page - 1].render(scale=scale, grayscale=True)
        grey = bitmap.to_numpy()
        return png(grey.reshape(grey.shape[0], grey.shape[1]))
    finally:
        document.close()


# endregion
# region The model


@dataclass(frozen=True)
class Reading:
    text: str
    model: str
    seconds: float
    input_tokens: int | None = None
    output_tokens: int | None = None


#: What a provider answers a model that cannot take the request: OpenAI's 400
#: for a text model and its 403 "You are not allowed to sample from this
#: model" for one the chat API does not serve, such as an embedding model,
#: vLLM's 400 for a model that is not multimodal, a 404 or 422 elsewhere. The
#: gateway does not say which models take images (HWORKS-3942 P0, H13), so the
#: answer to the request is the only test.
_REFUSED = (400, 403, 404, 415, 422)


def _refuses_images(error: Exception) -> bool:
    status = getattr(error, "status_code", None) or getattr(
        getattr(error, "response", None), "status_code", None
    )
    return status in _REFUSED


def refusal(model: str, reason: str) -> VisionRefused:
    return VisionRefused(
        f"pages without text are not scanned: {reason} Set llm.vision_model in "
        f"ontology.yaml to a model that reads images (now {model or 'llm.model'})."
    )


def refused_by(model: str, error: Exception) -> VisionRefused:
    return refusal(model, f"this model does not read images ({error}).")


def message(image: bytes) -> list[Any]:
    """The chat request for one rendered page: the instruction and the image
    as a data URL, which the OpenAI chat API and the LLM gateway take."""
    from langchain_core.messages import HumanMessage

    url = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
    return [
        HumanMessage(
            content=[
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {"url": url}},
            ]
        )
    ]


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    parts = [
        part.get("text", "") if isinstance(part, dict) else str(part)
        for part in content or ()
    ]
    return "".join(parts).strip()


class VisionReader:
    """Reads rendered pages with ``client``, a chat model client of the
    model named ``model``; :meth:`configured` builds it from
    ``ontology.yaml``."""

    def __init__(
        self,
        client: Any,
        model: str,
        *,
        invoke: Callable[[Any, list[Any]], Any] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._client = client
        self.model = model
        self._invoke = invoke
        self._clock = clock

    @classmethod
    def configured(cls, config: Any) -> VisionReader:
        """The reader of ``config``'s ``llm.vision_model``. Raises
        :class:`VisionRefused` when that model is not available."""
        from auto_ontology.hopsworks.models import ModelConfigError, configure_vision
        from auto_ontology.utils.llm_invoke import get_vision_llm_client

        try:
            model = configure_vision(config)
            client = get_vision_llm_client(max_tokens=MAX_TOKENS)
        except (ModelConfigError, OSError) as error:
            raise refusal(config.vision_model or "", f"{error}.") from error
        return cls(client, model)

    def read(self, image: bytes) -> Reading:
        """The text on the page ``image`` shows. Raises
        :class:`VisionRefused` when the model refuses images, and what the
        client raises otherwise."""
        invoke = self._invoke
        if invoke is None:
            from auto_ontology.utils.llm_invoke import invoke_with_retry

            invoke = invoke_with_retry
        started = self._clock()
        try:
            response = invoke(self._client, message(image))
        except Exception as error:
            if _refuses_images(error):
                raise refused_by(self.model, error) from error
            raise
        usage = getattr(response, "usage_metadata", None) or {}
        return Reading(
            text=_text(getattr(response, "content", response)),
            model=self.model,
            seconds=self._clock() - started,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
        )


# endregion


@dataclass
class Budget:
    """Pages a run may still send."""

    pages: int

    def take(self) -> bool:
        if self.pages <= 0:
            return False
        self.pages -= 1
        return True


@dataclass
class ScanOutcome:
    """What scanning one document's due pages did: the records as they are
    now, the text read per page, and whether the model refused images."""

    records: list[PageRecord]
    texts: dict[int, str]
    refused: VisionRefused | None = None


def scan_pages(
    data: bytes,
    records: Sequence[PageRecord],
    reader: VisionReader,
    budget: Budget,
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    render_page: Callable[[bytes, int], bytes] = render,
) -> ScanOutcome:
    """Send each due record of the PDF ``data`` to ``reader`` while
    ``budget`` lasts. A page the model reads becomes ``scanned``; one that
    fails is ``failed`` with one more attempt and the error. A refusal of
    images stops the scan with the page left as it was."""
    texts: dict[int, str] = {}
    out = {record.page: record for record in records}
    for record in due(records):
        if not budget.take():
            break
        try:
            reading = reader.read(render_page(data, record.page))
        except VisionRefused as refused:
            budget.pages += 1
            return ScanOutcome(sorted_records(out), texts, refused)
        except Exception as error:
            logger.warning("Scanning page %d failed: %s", record.page, error)
            out[record.page] = replace(
                record,
                state=FAILED,
                attempts=record.attempts + 1,
                model=reader.model,
                error=f"{type(error).__name__}: {error}"[:1000],
            )
            continue
        texts[record.page] = reading.text
        out[record.page] = replace(
            record,
            state=SCANNED,
            attempts=record.attempts + 1,
            model=reading.model,
            scanned_at=now(),
            characters=len(reading.text),
            error="",
        )
    return ScanOutcome(sorted_records(out), texts)


def sorted_records(records: dict[int, PageRecord]) -> list[PageRecord]:
    return [records[page] for page in sorted(records)]
