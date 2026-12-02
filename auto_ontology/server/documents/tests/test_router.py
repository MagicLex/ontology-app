# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The review routes of what documents state, through the app's identity
check and route permissions, against the session's store."""

from __future__ import annotations

import os

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from auto_ontology.dal import documents as graph
from auto_ontology.documents.items import (
    Citation,
    Extraction,
    ProcessItem,
    RelationItem,
    StepItem,
    TermItem,
)
from auto_ontology.documents.model import document_id
from auto_ontology.documents.writes import DocumentInfo, build
from auto_ontology.hopsworks import identity
from auto_ontology.server import authz
from auto_ontology.server.documents import router as documents
from auto_ontology.server.entities.tests.test_router import KEY, _signed

OWNER, EDITOR, READER = "owner", "editor", "reader"
VISION_REFUSAL = documents._vision_refusal
PATH = "Resources/docs/guide.md"


@pytest.fixture(autouse=True)
def require_store() -> None:
    if not os.environ.get("MYSQL_USER"):
        pytest.skip("MYSQL_* not set")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv(identity.KEY_ENV, KEY)
    monkeypatch.delenv("ONTOLOGY_DEV_USER", raising=False)
    roles = {OWNER: "admin", EDITOR: "editor", READER: "reader"}
    monkeypatch.setattr(identity.member_roles, "role", roles.get)
    monkeypatch.setattr(documents, "_store", lambda: None)
    app = FastAPI(dependencies=[Depends(authz.authorize)])
    app.add_middleware(authz.IdentityMiddleware)
    app.include_router(documents.router, prefix="/api")
    return TestClient(app)


@pytest.fixture
def stated() -> None:
    cited = Citation("p1", "A backorder is a kind of order line.")
    extraction = Extraction(
        terms=[
            TermItem("Backorder", "An order line that waits.", (), cited),
            TermItem("Order line", "One product on an order.", (), cited),
        ],
        relations=[RelationItem("IS_A", "Backorder", "Order line", cited)],
        processes=[
            ProcessItem(
                "Closing a month",
                (
                    StepItem(
                        1, "The clerk exports.", Citation("p2", "The clerk exports.")
                    ),
                ),
                Citation("p2", "The clerk exports."),
            )
        ],
    )
    info = DocumentInfo(document_id(PATH), PATH, "guide.md", ("glossary",), "h")
    graph.write_document(build(info, extraction, graph.snapshot()), 1)


def test_a_reader_lists_what_documents_state_without_quotes(client, stated) -> None:
    listed = client.get("/api/documents", headers=_signed(READER))
    assert listed.status_code == 200, listed.text
    (document,) = listed.json()["data"]
    assert (document["path"], document["items"]["extracted"]) == (PATH, 5)

    def backorder(who: str) -> dict:
        items = client.get(
            "/api/documents/items?kind=Term,IS_A&state=extracted", headers=_signed(who)
        )
        assert items.status_code == 200, items.text
        found = {(i["kind"], i["name"]): i for i in items.json()["data"]}
        assert set(found) == {
            ("Term", "Backorder"),
            ("Term", "Order line"),
            ("IS_A", "Backorder IS_A Order line"),
        }
        (citation,) = found[("Term", "Backorder")]["citations"]
        return citation

    seen = backorder(READER)
    assert (seen["document_id"], seen["path"]) == (document_id(PATH), PATH)
    assert (seen["quote"], seen["passage_id"]) == (None, None)
    quoted = backorder(EDITOR)
    assert quoted["quote"] == "A backorder is a kind of order line."
    assert quoted["passage_id"] == "p1"
    bad = client.get("/api/documents/items?state=proposed", headers=_signed(READER))
    assert bad.status_code == 422


def test_an_editor_certifies_and_rejects_and_a_reader_may_not(client, stated) -> None:
    (process,) = graph.list_items(kinds=["Process"])
    path = f"/api/documents/items/Process/{process['id']}"

    refused = client.post(f"{path}/certify", headers=_signed(READER))
    assert refused.status_code == 403

    certified = client.post(f"{path}/certify", headers=_signed(EDITOR))
    assert certified.status_code == 200, certified.text
    body = certified.json()["data"]
    assert (body["state"], body["decided_by"]) == ("certified", EDITOR)

    (relation,) = graph.list_items(kinds=["IS_A"])
    rejected = client.post(
        f"/api/documents/items/IS_A/{relation['id']}/reject", headers=_signed(OWNER)
    )
    assert rejected.json()["data"]["state"] == "rejected"

    missing = client.post(
        "/api/documents/items/Process/nope/reject", headers=_signed(OWNER)
    )
    assert missing.status_code == 404
    unknown = client.post("/api/documents/items/Table/x/reject", headers=_signed(OWNER))
    assert unknown.status_code == 422


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch):
    """The wwi documents read by the documents job, the returns notice's
    page without text skipped, behind the routes' store."""
    from auto_ontology.documents.tests.world import ROOT, World

    made = World()
    made.run([{"path": ROOT, "kinds": ["guide"]}])
    store = made.store()
    monkeypatch.setattr(documents, "_store", lambda: store)
    monkeypatch.setattr(documents, "_vision_refusal", lambda: None)
    return made


def _by_name(client: TestClient) -> dict[str, dict]:
    listed = client.get("/api/documents", headers=_signed(READER))
    assert listed.status_code == 200, listed.text
    return {d["name"]: d for d in listed.json()["data"]}


def test_a_reader_lists_each_documents_pages_kinds_and_requests(client, world) -> None:
    found = _by_name(client)

    assert len(found) == 5
    notice = found["wwi_returns_notice.pdf"]
    assert (notice["kinds"], notice["status"], notice["format"]) == (
        ["guide"],
        "read",
        "pdf",
    )
    pages = [notice[f"pages{part}"] for part in ("", "_with_text", "_scanned")]
    assert pages + [notice["pages_skipped"], notice["pages_failed"]] == [2, 1, 0, 1, 0]
    assert notice["scan_requested"] is False and notice["passages"] > 0
    # A reader is not told how many were rejected.
    assert notice["items"] == {"extracted": 0, "certified": 0}
    assert found["wwi_handbook.md"]["pages"] == 0


def test_an_editor_asks_for_a_scan_which_the_next_run_does(client, world) -> None:
    from auto_ontology.documents.tests.world import NOTICE, ROOT

    notice = document_id(NOTICE)
    refused = client.post(f"/api/documents/{notice}/scan", headers=_signed(READER))
    assert refused.status_code == 403

    asked = client.post(f"/api/documents/{notice}/scan", headers=_signed(EDITOR))
    assert asked.status_code == 200, asked.text
    body = asked.json()["data"]
    assert (body["scan_requested"], body["scan_requested_by"]) == (True, EDITOR)
    assert _by_name(client)["wwi_returns_notice.pdf"]["scan_requested"] is True

    from auto_ontology.dal import document_requests

    report = world.run(
        [{"path": ROOT, "kinds": ["guide"]}], requests=document_requests.requests()
    )
    assert (report.scanned, report.scans_done) == (1, [notice])
    assert document_requests.scans_done(report.scans_done) == 1
    assert _by_name(client)["wwi_returns_notice.pdf"]["scan_requested"] is False

    done = client.post(f"/api/documents/{notice}/scan", headers=_signed(OWNER))
    assert done.status_code == 409
    assert done.json()["detail"] == (
        "wwi_returns_notice.pdf has no page without text left to scan"
    )
    missing = client.post(f"/api/documents/{'0' * 32}/scan", headers=_signed(OWNER))
    assert missing.status_code == 404


def test_a_scan_is_refused_at_once_when_no_model_reads_images(
    client, world, monkeypatch: pytest.MonkeyPatch
) -> None:
    import copy

    from auto_ontology.documents.tests.world import NOTICE
    from auto_ontology.hopsworks.config import parse
    from auto_ontology.hopsworks.tests.test_config import DOCUMENT

    external = copy.deepcopy(DOCUMENT)
    external["llm"] = {"mode": "external", "model": "a-text-model"}
    monkeypatch.setattr(documents, "_config", lambda: parse(external))
    monkeypatch.delenv("LLM_URL", raising=False)
    monkeypatch.setattr(documents, "_vision_refusal", VISION_REFUSAL)

    refused = client.post(
        f"/api/documents/{document_id(NOTICE)}/scan", headers=_signed(OWNER)
    )

    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail.startswith("pages without text are not scanned: llm mode is external")
    assert detail.endswith(
        "Set llm.vision_model in ontology.yaml to a model that reads images "
        "(now llm.model)."
    )
    assert _by_name(client)["wwi_returns_notice.pdf"]["scan_requested"] is False


def test_a_scan_reads_the_vision_model_ontology_yaml_names_now(
    client, world, monkeypatch: pytest.MonkeyPatch
) -> None:
    import copy

    from auto_ontology.documents.tests.world import NOTICE
    from auto_ontology.hopsworks import config
    from auto_ontology.hopsworks.tests.test_config import DOCUMENT

    def named(model: str) -> config.OntologyConfig:
        found = copy.deepcopy(DOCUMENT)
        found["llm"] = {"mode": "external", "model": "a-text-model"}
        found["llm"]["vision_model"] = model
        return config.parse(found)

    now = [named("openai/gpt-5.4")]
    monkeypatch.setattr(config, "current", lambda: now[0])
    monkeypatch.delenv("LLM_URL", raising=False)
    monkeypatch.setattr(documents, "_vision_refusal", VISION_REFUSAL)
    scan = f"/api/documents/{document_id(NOTICE)}/scan"

    first = client.post(scan, headers=_signed(OWNER)).json()["detail"]
    now[0] = named("openai/gpt-4o")
    second = client.post(scan, headers=_signed(OWNER)).json()["detail"]

    assert first.endswith("(now openai/gpt-5.4).")
    assert second.endswith("(now openai/gpt-4o).")


def test_kinds_given_back_to_the_entry_show_at_once(
    client, world, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After ``PUT kinds`` with null the document shows its entry's kinds
    at once, not the owner's kinds the last run read it as until the next
    run."""
    import copy

    from auto_ontology.dal import document_requests
    from auto_ontology.documents.tests.world import ROOT
    from auto_ontology.hopsworks.config import parse
    from auto_ontology.hopsworks.tests.test_config import DOCUMENT

    entries = [{"path": ROOT, "kinds": ["guide"]}]
    configured = copy.deepcopy(DOCUMENT)
    configured["documents"] = entries
    monkeypatch.setattr(documents, "_config", lambda: parse(configured))
    path = f"/api/documents/{document_id(f'{ROOT}/wwi_order_guide.docx')}/kinds"
    glossary = client.put(path, json={"kinds": ["glossary"]}, headers=_signed(OWNER))
    assert glossary.status_code == 200, glossary.text
    world.run(entries, requests=document_requests.requests())
    assert _by_name(client)["wwi_order_guide.docx"]["kinds"] == ["glossary"]

    back = client.put(path, json={"kinds": None}, headers=_signed(OWNER)).json()

    assert (back["data"]["kinds"], back["data"]["kinds_set_by"]) == (["guide"], None)
    assert _by_name(client)["wwi_order_guide.docx"]["kinds"] == ["guide"]


def test_an_editor_changes_a_documents_kinds_and_a_reader_may_not(
    client, world
) -> None:
    from auto_ontology.documents.tests.world import ROOT

    guide = document_id(f"{ROOT}/wwi_order_guide.docx")
    path = f"/api/documents/{guide}/kinds"
    both = {"kinds": ["guide", "glossary"]}
    assert client.put(path, json=both, headers=_signed(READER)).status_code == 403
    for wrong in ({"kinds": []}, {"kinds": ["manual"]}):
        assert client.put(path, json=wrong, headers=_signed(EDITOR)).status_code == 422

    changed = client.put(path, json=both, headers=_signed(EDITOR))
    assert changed.status_code == 200, changed.text
    body = changed.json()["data"]
    assert (body["kinds"], body["kinds_set_by"]) == (["glossary", "guide"], EDITOR)

    back = client.put(path, json={"kinds": None}, headers=_signed(OWNER)).json()
    assert (back["data"]["kinds"], back["data"]["kinds_set_by"]) == (["guide"], None)
