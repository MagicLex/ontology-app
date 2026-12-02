# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Personal identifiers in running text, such as a document's passages
(HWORKS-3942 plan D10).

The column detector (:mod:`.rules`, :mod:`.detector`) decides from a
column's name and never sees a value; a passage has no name, so this finds
the identifiers themselves, by pattern and, where the identifier carries
one, its check digit: e-mail addresses, phone numbers written with a country
code and Swedish mobile numbers, Swedish personal and coordination numbers
(Luhn), US social security numbers, payment card numbers (Luhn) and IBANs
(ISO 7064 mod 97). The kinds are the column detector's categories. A
Swedish landline number without a country code is not found: written that
way it is more often a switchboard's or an office's than a person's, and the
same digit groups read as case numbers and counts.

:func:`redact` puts ``[<kind>]`` where each identifier was. Names and
addresses are not found: a pattern cannot tell them from the names of
products, places and organisations that documents are full of.

An e-mail address that names a function and not a person, such as
``registrator@`` or ``kundtjanst.lgr@``, is kept (:func:`role_address`): its
local part is one of :data:`ROLE_WORDS`, or of the words a system adds, and
each further part after a ``.``, ``-`` or ``_`` is such a word too or a
short unit code. Any other address is personal and replaced, so a role word
beside a name (``anna.info@``, ``info.andersson@``) does not keep one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

EMAIL = "email_address"
PHONE = "phone_number"
GOVERNMENT_ID = "government_id"
PAYMENT_CARD = "payment_card"
BANKING = "banking"

_EMAIL = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
#: ``+46 70 123 45 67``, ``+1 (555) 123-4567``, ``070-123 45 67``: a
#: country code and digit groups, or a Swedish mobile number. Neither may
#: touch another digit group: case numbers and counts written with spaces
#: (``Dnr 2024-000456``, ``2 076 512``) are runs of such groups.
_PHONE = re.compile(
    r"(?<![\w+\-/])(?<!\d )"
    r"(?:\+\d{1,3}[ -]?(?:\(\d{1,4}\)[ -]?)?\d{1,4}(?:[ -]?\d{2,4}){1,4}"
    r"|07[02369][ -]?\d{3}[ -]?\d{2}[ -]?\d{2})"
    r"(?![ -]?\d)(?!\w)"
)
#: ``YYMMDD-NNNN``, ``YYYYMMDD-NNNN``, ``YYMMDD+NNNN`` and the same without
#: the separator; a coordination number adds 60 to the day.
_PERSONAL_NUMBER = re.compile(
    r"(?<![\w-])(?:19|20)?(\d{2})(0[1-9]|1[0-2])(\d{2})[-+]?(\d{4})(?![\w-])"
)
_SSN = re.compile(
    r"(?<![\w-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\w-])"
)
#: A card number written whole or in hyphenated groups of four. Spaced
#: groups of four count only after a word that names a card, since a
#: table of four-digit counts reads the same.
_CARD = re.compile(r"(?<![\w-])(?:\d{13,19}|\d{4}(?:-\d{4}){2}-\d{1,7})(?![\w-])")
_SPACED_CARD = re.compile(r"(?<![\w-])\d{4}(?: \d{4}){2} \d{1,7}(?![\w-])")
_CARD_WORD = re.compile(
    r"(?i)\b(?:card|kort|kreditkort|betalkort|visa|mastercard|amex)\b[^\n]{0,40}$"
)
_IBAN = re.compile(
    r"(?<!\w)[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?(?!\w)"
)


#: Local parts of an address that name a function of an organisation, in
#: English and Swedish, written folded (:func:`fold`).
ROLE_WORDS = frozenset(
    {
        "abuse",
        "admin",
        "administration",
        "administrator",
        "arkiv",
        "arkivet",
        "billing",
        "bokning",
        "booking",
        "bygglov",
        "contact",
        "dataskydd",
        "dataskyddsombud",
        "diarium",
        "do-not-reply",
        "donotreply",
        "dpo",
        "ekonomi",
        "faktura",
        "fakturor",
        "feedback",
        "finance",
        "forsaljning",
        "gdpr",
        "hello",
        "helpdesk",
        "hostmaster",
        "hr",
        "info",
        "information",
        "inkop",
        "invoice",
        "invoices",
        "it",
        "itsupport",
        "jobb",
        "jobs",
        "kansli",
        "kansliet",
        "klagomal",
        "kommun",
        "kommunen",
        "kommunikation",
        "kommunstyrelsen",
        "kontakt",
        "kontoret",
        "kundcenter",
        "kundservice",
        "kundtjanst",
        "lantmateri",
        "lantmateriet",
        "mail",
        "marketing",
        "media",
        "medborgarservice",
        "miljo",
        "miljoforvaltningen",
        "news",
        "newsletter",
        "no-reply",
        "no_reply",
        "noreply",
        "notifications",
        "nyheter",
        "nyhetsbrev",
        "office",
        "order",
        "orders",
        "personal",
        "post",
        "postmaster",
        "press",
        "privacy",
        "procurement",
        "purchasing",
        "reception",
        "receptionen",
        "recruitment",
        "registrator",
        "registratur",
        "rekrytering",
        "sales",
        "security",
        "service",
        "servicecenter",
        "servicedesk",
        "socialtjansten",
        "stadsbyggnad",
        "support",
        "synpunkter",
        "upphandling",
        "vaxel",
        "webmaster",
    }
)
#: A unit after a role word, ``lgr`` in ``kundtjanst.lgr``: two to four
#: consonants or digits, so that no short first name passes for one.
_UNIT = re.compile(r"[bcdfghjklmnpqrstvwxz0-9]{2,4}")
_PARTS = re.compile(r"[._-]")
_FOLDED = str.maketrans({"å": "a", "ä": "a", "ö": "o"})


def fold(word: str) -> str:
    """``word`` lower-cased, with å, ä and ö as a, a and o."""
    return word.strip().lower().translate(_FOLDED)


def role_address(address: str, words: Iterable[str] = ()) -> bool:
    """Whether the e-mail ``address`` names a function, not a person: its
    local part, folded, is one of :data:`ROLE_WORDS` or ``words``, or is
    such a word followed by parts that each are one or a unit code."""
    known = ROLE_WORDS | {fold(word) for word in words}
    local = fold(address.rsplit("@", 1)[0])
    if local in known:
        return True
    first, *rest = _PARTS.split(local)
    return (
        first in known
        and bool(rest)
        and all(part in known or _UNIT.fullmatch(part) for part in rest)
    )


@dataclass(frozen=True)
class Found:
    kind: str
    start: int
    end: int


def _luhn(digits: str) -> bool:
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _personal_number(match: re.Match[str]) -> bool:
    year, month, day, rest = match.groups()
    number = int(day)
    if not (1 <= number <= 31 or 61 <= number <= 91):
        return False
    return _luhn(f"{year}{month}{day}{rest}")


def _card(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    return 13 <= len(digits) <= 19 and len(set(digits)) > 1 and _luhn(digits)


def _iban(text: str) -> bool:
    compact = text.replace(" ", "")
    if not 15 <= len(compact) <= 34:
        return False
    moved = compact[4:] + compact[:4]
    number = "".join(str(int(char, 36)) for char in moved)
    return int(number) % 97 == 1


def find(text: str, role_words: Iterable[str] = ()) -> list[Found]:
    """The identifiers in ``text``, in order and not overlapping; where two
    patterns take the same characters, the first kind below wins: e-mail,
    IBAN, personal number, social security number, card, phone. A role
    address (:func:`role_address`, with ``role_words`` added) is not one,
    and nothing inside it is either."""
    words = tuple(role_words)
    candidates: list[Found] = []
    roles: list[Found] = []
    for kind, pattern, check in (
        (EMAIL, _EMAIL, None),
        (BANKING, _IBAN, lambda m: _iban(m[0])),
        (GOVERNMENT_ID, _PERSONAL_NUMBER, _personal_number),
        (GOVERNMENT_ID, _SSN, None),
        (PAYMENT_CARD, _CARD, lambda m: _card(m[0])),
        (
            PAYMENT_CARD,
            _SPACED_CARD,
            lambda m: _card(m[0]) and bool(_CARD_WORD.search(text[: m.start()])),
        ),
        (PHONE, _PHONE, None),
    ):
        for match in pattern.finditer(text):
            if kind == EMAIL and role_address(match[0], words):
                roles.append(Found(kind, match.start(), match.end()))
            elif check is None or check(match):
                candidates.append(Found(kind, match.start(), match.end()))
    kept: list[Found] = []
    for found in [*roles, *candidates]:
        if all(found.end <= other.start or found.start >= other.end for other in kept):
            kept.append(found)
    return sorted(
        (found for found in kept if found not in roles), key=lambda found: found.start
    )


def redact(text: str, role_words: Iterable[str] = ()) -> tuple[str, tuple[str, ...]]:
    """``text`` with each identifier :func:`find` finds replaced by
    ``[<kind>]``, and the kinds it replaced, each once, in order of first
    appearance. ``role_words`` are a system's own role words."""
    found = find(text, role_words)
    if not found:
        return text, ()
    parts: list[str] = []
    position = 0
    for item in found:
        parts.append(text[position : item.start])
        parts.append(f"[{item.kind}]")
        position = item.end
    parts.append(text[position:])
    return "".join(parts), tuple(dict.fromkeys(item.kind for item in found))
