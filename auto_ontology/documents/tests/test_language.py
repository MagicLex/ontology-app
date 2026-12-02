# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The language of a text, the system's language and the language the
generator writes in."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from auto_ontology.documents import language

ENGLISH = (
    "The quantity times the unit price, summed over the order lines of "
    "delivered and shipped orders. Cancelled orders carry no revenue."
)
SWEDISH = (
    "Ett företag som köper produkter av Wide World Importers, till exempel en "
    "presentbutik eller en stormarknad. En order med status Avbruten räknas "
    "inte in i intäkten."
)


def test_a_text_has_the_language_of_most_of_its_function_words() -> None:
    assert language.detect(ENGLISH) == "en"
    assert language.detect(SWEDISH) == "sv"
    assert (
        language.detect("| order_id | sales_orders | quantity | unit_price |") is None
    )
    assert language.detect("Kund") is None


def test_the_majority_is_by_characters() -> None:
    found, characters = language.majority([ENGLISH, SWEDISH, SWEDISH, "| a | b |"])
    assert found == "sv"
    assert characters == {"en": len(ENGLISH), "sv": 2 * len(SWEDISH)}
    assert language.majority(["| a | b |"]) == (None, {})


@pytest.fixture
def unrecorded() -> Iterator[None]:
    from auto_ontology.dal import schema as s
    from auto_ontology.dal.session import store
    from auto_ontology.infra.mysql import store_configured

    if not store_configured():
        pytest.skip("MYSQL_* not set")

    def forget() -> None:
        table = s.configurations
        store().query_write(
            table.delete().where(table.c.key == language.CONFIGURATION_KEY)
        )

    forget()
    yield
    forget()


def test_the_language_is_recorded_once_and_ontology_yaml_wins(unrecorded) -> None:
    assert language.system_language(None) is None
    assert language.record("sv") == "sv"
    assert language.record("en") == "sv"
    assert language.system_language(None) == "sv"
    assert language.system_language("de") == "de"


def test_the_generator_is_told_to_write_in_any_language_but_english() -> None:
    assert language.instruction("each description") == ""
    with language.writing("sv"):
        assert language.instruction("each description", ", and so on") == (
            "\n\nWrite each description in Swedish (sv), and so on."
        )
        with language.writing("en"):
            assert language.instruction("each description") == ""
    assert language.instruction("each description") == ""


def test_compiles_descriptions_are_asked_for_in_the_systems_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from auto_ontology.semantic import attribute_descriptions, deterministic
    from auto_ontology.semantic import term_extractor
    from auto_ontology.semantic.models import ColumnAttributeSpec

    asked: list[str] = []

    def invoke(messages, schema, **kwargs):
        asked.append(messages[0].content)
        return None

    monkeypatch.setattr(term_extractor, "safe_invoke_structured_nr", invoke)
    monkeypatch.setattr(deterministic, "safe_invoke_structured_nr", invoke)
    monkeypatch.setattr(attribute_descriptions, "store_attribute_descriptions", len)
    spec = ColumnAttributeSpec(source_column="amount", name="amount", datatype="int")

    with language.writing("sv"):
        term_extractor.extract_term({"name": "orders"}, {}, [spec])
        deterministic._describe_column_batch([{"name": "amount"}], {})
        attribute_descriptions._describe_batch(
            [
                {
                    "column_name": "amount",
                    "column_id": "c",
                    "attribute_id": "a",
                    "term_name": "Order",
                    "table_name": "orders",
                }
            ],
            {},
            {},
        )
    inside = list(asked)
    term_extractor.extract_term({"name": "orders"}, {}, [spec])

    assert len(inside) == 3
    assert all(
        prompt.endswith(".") and "in Swedish (sv)" in prompt for prompt in inside
    )
    assert "each Term's description in Swedish (sv), and names" in inside[0]
    assert asked[3:] and not any("Swedish" in prompt for prompt in asked[3:])
