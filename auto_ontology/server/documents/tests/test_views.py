# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""What the Exploration page, the Documents page and a Term's page read of
the documents: the wwi example documents written by the documents job with
a perfect model, through the app's identity check and route permissions."""

from __future__ import annotations

import os
from collections import Counter
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from auto_ontology.dal import documents as graph
from auto_ontology.dal.tests.builders import Ontology
from auto_ontology.documents.items import (
    Citation,
    Extraction,
    ProcessItem,
    RuleItem,
    StepItem,
)
from auto_ontology.documents.model import document_id
from auto_ontology.documents.tests.support import expected, oracle_model
from auto_ontology.documents.tests.world import ENTRIES, World
from auto_ontology.documents.writes import DocumentInfo, build
from auto_ontology.hopsworks import identity
from auto_ontology.server import authz
from auto_ontology.server.documents import router as documents
from auto_ontology.server.entities.tests.test_router import KEY, _signed

OWNER, EDITOR, READER = "owner", "editor", "reader"
PROJECT = 119


@pytest.fixture(autouse=True)
def require_store() -> None:
    if not os.environ.get("MYSQL_USER"):
        pytest.skip("MYSQL_* not set")


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, world: World) -> TestClient:
    monkeypatch.setenv(identity.KEY_ENV, KEY)
    monkeypatch.delenv("ONTOLOGY_DEV_USER", raising=False)
    roles = {OWNER: "admin", EDITOR: "editor", READER: "reader"}
    monkeypatch.setattr(identity.member_roles, "role", roles.get)
    monkeypatch.setattr(documents, "_store", world.store)
    monkeypatch.setattr(documents, "_project_id", lambda: PROJECT)
    app = FastAPI(dependencies=[Depends(authz.authorize)])
    app.add_middleware(authz.IdentityMiddleware)
    app.include_router(documents.router, prefix="/api")
    return TestClient(app)


@pytest.fixture
def wwi(world: World) -> None:
    """The five wwi documents read, stored and written to the graph, over
    the sales tables the handbook's dictionary describes, each represented
    by the labelled system's Term."""
    from auto_ontology.documents.tests.support import labelled
    from auto_ontology.jobs.documents import extract_and_write

    ontology = Ontology()
    schema = ontology.schema(ontology.database(f"sales-{ontology.prefix}"))
    tables: dict[str, str] = {}
    for row in expected()["wwi_handbook.md"]["columns"]:
        if row["table"] not in tables:
            tables[row["table"]] = ontology.table(schema, row["table"])
        ontology.column(tables[row["table"]], row["column"])
    for term, table in zip(labelled()["system"]["terms"], tables.values(), strict=True):
        ontology.term(term["name"], represents=[table], description=term["description"])
    world.run(ENTRIES)
    extract_and_write(world.last, oracle_model())


def get(client: TestClient, path: str, who: str = READER) -> Any:
    response = client.get(path, headers=_signed(who))
    assert response.status_code == 200, response.text
    return response.json()["data"]


def by_name(nodes: list[dict]) -> dict[tuple[str, str], dict]:
    return {(n["kind"], n["name"]): n for n in nodes}


def test_the_graph_draws_the_documents_entities_and_relationships(client, wwi) -> None:
    found = get(client, "/api/documents/graph", EDITOR)
    nodes = by_name(found["nodes"])
    names = {n["id"]: n["name"] for n in found["nodes"]}
    kinds = Counter(link["kind"] for link in found["links"])
    # What the rules keep with no meaning asked: the relations through the
    # generic words no Term of the system has by name are refused, and so is
    # the one to a word no document defines.
    assert (kinds["IS_A"], kinds["PART_OF"], kinds["RELATED_TO"]) == (2, 1, 3)
    assert ("Term", "Dock slot") not in nodes
    related = {
        (
            names[link["source"]],
            link["name"],
            link["cardinality"],
            names[link["target"]],
        )
        for link in found["links"]
        if link["kind"] == "RELATED_TO"
    }
    assert ("Customer", "places", "one to many", "Sales Order") in related
    assert ("Pick wave", "holds", "one to many", "Chiller stock") in related
    assert {n["name"] for n in found["nodes"] if n["kind"] == "Document"} == {
        "wwi_codes.xlsx",
        "wwi_glossary.pdf",
        "wwi_handbook.md",
        "wwi_order_guide.docx",
        "wwi_returns_notice.pdf",
    }
    roles = {name for kind, name in nodes if kind == "Role"}
    assert roles >= {"Salesperson", "Credit controller", "Sales manager"}
    systems = {name for kind, name in nodes if kind == "System"}
    assert systems >= {"Order system", "CRM", "Finance system"}
    customer = nodes[("Term", "Customer")]
    assert (customer["source"], customer["state"]) == ("semantic", None)
    # The glossary defines Customer: the table's Term takes the definition
    # and stays one of the Terms from data.
    assert not customer["glossary"] and nodes[("Term", "Chiller stock")]["glossary"]
    assert customer["text"].startswith("A business that buys products")

    rule = nodes[
        ("BusinessRule", "An order with status Cancelled is left out of revenue.")
    ]
    (citation,) = rule["items"][0]["citations"]
    assert citation["heading"].endswith("Business rules")
    assert citation["link"] == (
        f"/p/{PROJECT}/settings/fb/path/Resources/wwi?file=wwi_order_guide.docx"
    )
    chiller = next(
        link
        for link in found["links"]
        if link["kind"] == "IS_A" and names[link["source"]] == "Chiller stock"
    )
    (citation,) = chiller["item"]["citations"]
    assert (citation["page"], citation["origin"]) == (2, "text")
    assert citation["link"] == (
        f"/p/{PROJECT}/settings/fb/path/Resources/wwi?file=wwi_glossary.pdf&page=2"
    )
    cited = {
        names[link["target"]]
        for link in found["links"]
        if link["kind"] == "CITES" and link["source"] == customer["id"]
    }
    assert cited == {"wwi_glossary.pdf"}


def _processes(client: TestClient, who: str = READER) -> dict[str, Any]:
    response = client.get("/api/documents/processes", headers=_signed(who))
    assert response.status_code == 200, response.text
    return response.json()


def _rules_of(found: dict[str, Any], process: dict[str, Any]) -> set[str]:
    return {
        rule["name"]
        for rule in found["rules"]
        if set(rule["documents"]) & set(process["documents"])
    }


def test_the_processes_have_their_steps_in_order_in_lanes_and_rules(
    client, wwi
) -> None:
    found = _processes(client, EDITOR)
    processes = {p["name"]: p for p in found["data"]}
    assert set(processes) == {
        "Taking a sales order",
        "Handling a return",
        "Closing a month",
    }
    assert sum(len(p["steps"]) for p in processes.values()) == 11
    taking = processes["Taking a sales order"]
    assert [s["position"] for s in taking["steps"]] == [1, 2, 3, 4]
    second = taking["steps"][1]
    assert [r["name"] for r in second["roles"]] == ["Credit controller"]
    assert [s["name"] for s in second["systems"]] == ["Order system"]
    assert second["roles"][0]["via"]["kind"] == "PERFORMS"
    assert _rules_of(found, taking) == {
        "An order with status Cancelled is left out of revenue.",
        "Revenue is counted on the order date, not on the delivery date.",
        "Unit prices are stored in US cents and shown in dollars.",
    }
    closing = processes["Closing a month"]
    assert [s["roles"][0]["name"] for s in closing["steps"]] == [
        "Finance clerk",
        "Finance clerk",
        "Sales manager",
    ]
    assert "A month is closed on the third working day of the next month." in _rules_of(
        found, closing
    )
    assert all("rules" not in process for process in found["data"])
    assert len({rule["id"] for rule in found["rules"]}) == len(found["rules"])
    (citation,) = taking["steps"][0]["item"]["citations"]
    assert citation["heading"].endswith("Taking a sales order")


def test_a_documents_rules_come_once_whatever_the_number_of_its_processes(
    client,
) -> None:
    """A document's rules are listed once, not under each of its
    processes: the read does not grow with processes times rules."""
    path = "Resources/docs/handbook.md"
    extraction = Extraction(
        processes=[
            ProcessItem(
                f"Process {p}",
                (StepItem(1, f"Step of {p}.", Citation(f"s{p}", f"Step of {p}.")),),
                Citation(f"s{p}", f"Step of {p}."),
            )
            for p in range(6)
        ],
        rules=[
            RuleItem(f"Rule {r} holds.", Citation(f"r{r}", f"Rule {r} holds."))
            for r in range(40)
        ],
    )
    info = DocumentInfo(document_id(path), path, "handbook.md", ("guide",), "h")
    graph.write_document(build(info, extraction, graph.snapshot()), 1)

    found = _processes(client, EDITOR)

    assert (found["count"], len(found["rules"])) == (6, 40)
    # A citation for each process, each step and each rule, once.
    assert len(list(documents._citations_in(found))) == 6 + 6 + 40


def test_a_rejected_statement_is_shown_to_whoever_may_decide_and_nobody_else(
    client, wwi
) -> None:
    chiller = next(
        i
        for i in graph.list_items(kinds=["IS_A"])
        if i["source"]["name"] == "Chiller stock"
    )
    graph.reject("IS_A", chiller["id"], by=OWNER)
    (picker,) = [
        i for i in graph.list_items(kinds=["Role"]) if i["name"] == "Warehouse picker"
    ]
    graph.reject("Role", picker["id"], by=OWNER)

    def drawn(who: str) -> tuple[set[str], set[str]]:
        found = get(client, "/api/documents/graph", who)
        return (
            {link["id"] for link in found["links"]},
            {node["id"] for node in found["nodes"]},
        )

    links, nodes = drawn(READER)
    assert chiller["id"] not in links and picker["id"] not in nodes
    links, nodes = drawn(EDITOR)
    assert chiller["id"] in links and picker["id"] in nodes
    (shown,) = [
        n
        for n in get(client, "/api/documents/graph", EDITOR)["nodes"]
        if n["id"] == picker["id"]
    ]
    assert shown["state"] == "rejected"

    def lanes(who: str) -> set[str]:
        return {
            role["name"]
            for process in _processes(client, who)["data"]
            for step in process["steps"]
            for role in step["roles"]
        }

    assert "Warehouse picker" not in lanes(READER)
    assert "Warehouse picker" in lanes(OWNER)

    assert get(client, "/api/documents/items?state=rejected", READER) == []
    assert {
        i["id"] for i in get(client, "/api/documents/items?state=rejected", EDITOR)
    } == {
        chiller["id"],
        picker["id"],
    }
    listed = get(client, "/api/documents", READER)
    assert all("rejected" not in d["items"] for d in listed)
    assert (
        sum(d["items"]["rejected"] for d in get(client, "/api/documents", OWNER)) == 2
    )


def test_a_terms_statements_are_its_own_its_additions_and_its_relationships(
    client, wwi
) -> None:
    (chiller,) = [
        i for i in graph.list_items(kinds=["Term"]) if i["name"] == "Chiller stock"
    ]
    found = get(client, f"/api/documents/items?node_id={chiller['id']}")
    about = {(i["kind"], i["name"]) for i in found}
    assert about == {
        ("Term", "Chiller stock"),
        ("IS_A", "Chiller stock IS_A Product"),
        ("RELATED_TO", "holds"),
    }
    term = next(i for i in found if i["kind"] == "Term")
    assert term["languages"] == {"kylvara": "sv"}
    assert "cold stock" in term["synonyms"] and term["codes"] == ["CH"]


def test_a_rule_about_a_table_and_a_system_named_as_a_data_source(client) -> None:
    ontology = Ontology()
    database = ontology.database(f"crm-{ontology.prefix}")
    schema = ontology.schema(
        database, "crm", source={"data_source": "CRM", "tables": []}
    )
    orders = ontology.table(schema, "orders", columns=["status"])
    cited = Citation("p1", "A cancelled order is not revenue.")
    extraction = Extraction(
        processes=[
            ProcessItem(
                "Handling a return",
                (
                    StepItem(
                        1,
                        "The agent registers the return.",
                        Citation("p2", "The agent registers the return."),
                        role="Agent",
                        systems=("CRM",),
                    ),
                ),
                Citation("p2", "The agent registers the return."),
            )
        ],
        rules=[RuleItem("A cancelled order is not revenue.", cited, about=("orders",))],
    )
    path = "Resources/docs/guide.md"
    info = DocumentInfo(document_id(path), path, "guide.md", ("guide",), "h")
    graph.write_document(build(info, extraction, graph.snapshot()), 1)

    found = get(client, "/api/documents/graph")
    names = {n["id"]: (n["kind"], n["name"]) for n in found["nodes"]}
    links = {
        (link["kind"], names[link["source"]], names[link["target"]])
        for link in found["links"]
        if link["kind"] in ("ABOUT", "SAME_AS")
    }
    assert links == {
        (
            "ABOUT",
            ("BusinessRule", "A cancelled order is not revenue."),
            ("Table", "orders"),
        ),
        ("SAME_AS", ("System", "CRM"), ("Schema", "crm")),
    }
    assert orders in names
    (rule,) = [n for n in found["nodes"] if n["kind"] == "BusinessRule"]
    (citation,) = rule["items"][0]["citations"]
    assert (citation["page"], citation["link"]) == (
        None,
        f"/p/{PROJECT}/settings/fb/path/Resources/docs?file=guide.md",
    )


#: Of a citation: what only a member who may read the passages gets.
PASSAGE = ("passage_id", "quote", "page", "heading", "sheet", "cell_range", "origin")


def _values(value: Any, name: str) -> list[Any]:
    """Every value under the key ``name`` anywhere in ``value``."""
    if isinstance(value, dict):
        return [
            found
            for key, inner in value.items()
            for found in ([inner] if key == name else []) + _values(inner, name)
        ]
    if isinstance(value, list):
        return [found for inner in value for found in _values(inner, name)]
    return []


@pytest.mark.parametrize(
    "route",
    [
        "/api/documents/items",
        "/api/documents/items?node_id={column}",
        "/api/documents/items?node_id={term}",
        "/api/documents/graph",
        "/api/documents/processes",
        "/api/documents",
    ],
)
@pytest.mark.parametrize("who", [OWNER, EDITOR, READER])
def test_quotes_and_passages_go_only_to_members_who_may_read_the_passages(
    client, wwi, who, route
) -> None:
    from auto_ontology.retrieval.semantic_chat.citations import link

    chiller = next(
        i for i in graph.list_items(kinds=["Term"]) if i["name"] == "Chiller stock"
    )
    column = next(
        i["target"]["id"]
        for i in graph.list_items(kinds=["addition"])
        if i["target"]["kind"] == "Column"
    )

    response = client.get(
        route.format(column=column, term=chiller["id"]), headers=_signed(who)
    )
    assert response.status_code == 200, response.text
    found = response.json()

    cited = list(documents._citations_in(found))
    if route == "/api/documents":
        assert cited == [] and _values(found, "quote") == []
        return
    assert cited
    for citation in cited:
        assert citation["document_id"] and citation["path"]
        if who == READER:
            assert [citation[key] for key in PASSAGE] == [None] * len(PASSAGE)
            assert citation["link"] == link(PROJECT, citation["path"], None)
        else:
            assert citation["quote"] and citation["passage_id"]
    if who == READER:
        assert [q for q in _values(found, "quote") if q is not None] == []
        assert [p for p in _values(found, "passage_id") if p is not None] == []


def test_a_system_without_documents_has_an_empty_graph_and_no_processes(
    client,
) -> None:
    assert get(client, "/api/documents/graph") == {"nodes": [], "links": []}
    assert _processes(client) == {"data": [], "count": 0, "rules": []}


def test_a_file_link_encodes_each_part_as_the_file_browser_reads_it() -> None:
    from auto_ontology.retrieval.semantic_chat.citations import link

    assert link(7, "Resources/a b+c/Kund #1 åäö.pdf", 3) == (
        "/p/7/settings/fb/path/Resources/a%20b%2Bc"
        "?file=Kund%20%231%20%C3%A5%C3%A4%C3%B6.pdf&page=3"
    )
