# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import pytest

from auto_ontology.pii_detection.text import find, redact, role_address


@pytest.mark.parametrize(
    "text, kind",
    [
        ("Write to anna.berg@example.se for a copy.", "email_address"),
        ("Ring +46 70 123 45 67 efter kl 9.", "phone_number"),
        ("Mobil 070-123 45 67.", "phone_number"),
        ("Call +1 (555) 123-4567 today.", "phone_number"),
        ("Personnummer 811228-9874 anges.", "government_id"),
        ("Personnummer 198112289874 anges.", "government_id"),
        ("Samordningsnummer 701063-2391.", "government_id"),
        ("SSN 078-05-1120 on file.", "government_id"),
        ("Card 4111 1111 1111 1111 expires.", "payment_card"),
        ("Charged to 4111-1111-1111-1111.", "payment_card"),
        ("Kortnummer: 4111111111111111.", "payment_card"),
        ("IBAN SE45 5000 0000 0583 9825 7466.", "banking"),
    ],
)
def test_an_identifier_is_replaced_by_its_kind(text: str, kind: str) -> None:
    redacted, kinds = redact(text)
    assert kinds == (kind,)
    assert f"[{kind}]" in redacted
    assert not any(char.isdigit() for char in redacted.split(f"[{kind}]")[1][:3])


@pytest.mark.parametrize(
    "text",
    [
        "Kundtjänst nås på 031-365 00 00 vardagar.",
        "The order total was 1 234 567 kr on 2026-12-01.",
        "Personnummer 811228-9875 has a wrong check digit.",
        "Order 4111 1111 1111 1112 is not a card.",
        "Section 12.3.4 and table 2026-11-30.",
        "Revenue grew 12 % to 3 500 000 SEK.",
        "Ärende L2025-000123 och Dnr 2024-000456, diarienummer 000789/2024.",
        "Över 1 000 000 kronor - 10 000 000 kronor.",
        "Ytor (kvm) 1 200 400 2 076 512 2 310 900.",
        "Ärenden (antal) 4111 1111 1111 1111",
        "Summa 612 300 2 071 450 -1 459 150",
    ],
)
def test_numbers_that_are_not_identifiers_stay(text: str) -> None:
    assert redact(text) == (text, ())


def test_each_kind_is_reported_once_in_order_of_appearance() -> None:
    text = "Mail a@b.se, ring +46 8 123 456 78 eller mail c@d.se."
    redacted, kinds = redact(text)
    assert kinds == ("email_address", "phone_number")
    assert redacted == (
        "Mail [email_address], ring [phone_number] eller mail [email_address]."
    )
    assert [found.kind for found in find(text)] == [
        "email_address",
        "phone_number",
        "email_address",
    ]


@pytest.mark.parametrize(
    "address",
    [
        "info@example.se",
        "Registrator@wwi.example.se",
        "kundtjanst@example.se",
        "no-reply@example.com",
        "kundtjanst.lgr@example.se",
        "info-miljo@example.se",
        "support_it@example.com",
    ],
)
def test_a_role_address_is_kept(address: str) -> None:
    text = f"Skriv till {address} för frågor."
    assert role_address(address)
    assert redact(text) == (text, ())


@pytest.mark.parametrize(
    "address",
    [
        "anna.berg@example.se",
        "anna.info@example.se",
        "info.andersson@example.se",
        "info.eva@example.se",
        "ab@example.se",
        "jsmith@example.com",
        "registrator.anna.berg@example.se",
    ],
)
def test_a_personal_address_is_replaced_even_beside_a_role_word(address: str) -> None:
    assert not role_address(address)
    assert redact(f"Skriv till {address}.") == (
        "Skriv till [email_address].",
        ("email_address",),
    )


def test_role_words_are_compared_folded() -> None:
    assert role_address("MILJO@example.se")
    assert role_address("planering@example.se", ["Planering"])
    assert role_address("lansstyrelsen@example.se", ["länsstyrelsen"])
    assert not role_address("lansstyrelsen@example.se")


def test_a_system_adds_role_words_and_a_name_stays_personal() -> None:
    text = "Frågor: planering@example.se eller per.planering@example.se."
    assert redact(text, ["planering"]) == (
        "Frågor: planering@example.se eller [email_address].",
        ("email_address",),
    )
    assert redact(text)[0] == "Frågor: [email_address] eller [email_address]."


def test_a_passage_with_a_role_and_a_personal_address_loses_only_the_personal() -> None:
    text = "Ansökan till registrator@example.se, handläggare anna.berg@example.se."
    redacted, kinds = redact(text)
    assert redacted == (
        "Ansökan till registrator@example.se, handläggare [email_address]."
    )
    assert kinds == ("email_address",)
    assert [(found.start, found.end) for found in find(text)] == [
        (text.index("anna"), text.index("se.", text.index("anna")) + 2)
    ]


def test_only_role_addresses_leave_nothing_to_report() -> None:
    assert redact("Mail info@example.se or support@example.com.")[1] == ()
