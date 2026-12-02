# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The language of a text, and the language of a system (HWORKS-3744).

What a document states is extracted in the document's own language; what
the app writes for the glossary where no document or person gave a text
(compile's descriptions of Terms, columns and column attributes) is
written in the system's language.

:func:`detect` names the language of a text by the share of its words that
are the function words of each language of :data:`LANGUAGES` (``och``,
``the``, ``und``): a text with too few of them, as a table of codes or
identifiers is, has none. The system's language is ``ontology.yaml``'s
``language`` when it names one, else the one the documents job recorded
the first time it saw glossary and guide passages, the language most of
their characters are in (:func:`majority`); it is recorded once, so it does
not change from run to run (:func:`system_language`).
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

logger = logging.getLogger(__name__)

#: ISO 639-1 code to the language's name and its commonest function words.
LANGUAGES: dict[str, tuple[str, frozenset[str]]] = {
    "en": (
        "English",
        frozenset(
            "the of and to a in is that for it as with on are be by this an "
            "or from at which not its was has have when each one".split()
        ),
    ),
    "sv": (
        "Swedish",
        frozenset(
            "och att det som en är av för på med den till har inte ett om de "
            "eller när varje i vid från hos".split()
        ),
    ),
    "da": (
        "Danish",
        frozenset(
            "og at det som en er af for på med den til har ikke et om de "
            "eller når hver fra ved".split()
        ),
    ),
    "nb": (
        "Norwegian",
        frozenset(
            "og at det som en er av for på med den til har ikke et om de "
            "eller når hver fra ved ikkje".split()
        ),
    ),
    "de": (
        "German",
        frozenset(
            "der die das und ist zu den von mit sich des auf für nicht ein "
            "eine dem im oder wenn wird".split()
        ),
    ),
    "fr": (
        "French",
        frozenset(
            "le la les de des et est un une du en que pour dans par sur au "
            "pas ou qui sont avec".split()
        ),
    ),
    "es": (
        "Spanish",
        frozenset(
            "el la los las de del y que en un una es por para con no se su "
            "al lo como o".split()
        ),
    ),
    "nl": (
        "Dutch",
        frozenset(
            "de het een en van is dat op te in voor met zijn niet aan er "
            "door wordt bij of".split()
        ),
    ),
    "fi": (
        "Finnish",
        frozenset(
            "ja on ei se että tai kun jos mutta myös ovat oli joka sekä "
            "kuin niin sen".split()
        ),
    ),
}

#: Words a text needs to have a language, and the share of them that must
#: be the function words of the language found.
MIN_WORDS = 8
MIN_SHARE = 0.08
#: The key of the recorded language in the app's configurations.
CONFIGURATION_KEY = "system_language"

_WORD = re.compile(r"[^\W\d_]+")


def name(code: str) -> str:
    """The English name of the language ``code``, or the code itself."""
    found = LANGUAGES.get(code)
    return found[0] if found else code


def detect(text: str) -> str | None:
    """The language of ``text``: the one whose function words are the most
    of its words, when they are at least :data:`MIN_SHARE` of
    :data:`MIN_WORDS` or more; ``None`` otherwise. Danish and Norwegian,
    which share most of theirs, are told apart by little."""
    words = [word.casefold() for word in _WORD.findall(text)]
    if len(words) < MIN_WORDS:
        return None
    scores = {
        code: sum(word in found for word in words)
        for code, (_, found) in LANGUAGES.items()
    }
    best = max(scores, key=lambda code: scores[code])
    if scores[best] < MIN_SHARE * len(words):
        return None
    return best


def majority(texts: Iterable[str]) -> tuple[str | None, Counter[str]]:
    """The language most of the characters of ``texts`` are in, and the
    characters of each, over the texts that have one."""
    characters: Counter[str] = Counter()
    for text in texts:
        found = detect(text)
        if found is not None:
            characters[found] += len(text)
    best = characters.most_common(1)
    return (best[0][0] if best else None), characters


def recorded() -> str | None:
    """The language the documents job recorded, ``None`` before it did."""
    from auto_ontology.dal.settings import get_configuration

    return get_configuration(CONFIGURATION_KEY)


def record(code: str) -> str:
    """Record ``code`` as the system's language unless one is recorded;
    returns the recorded one."""
    from auto_ontology.dal.settings import seed_configuration

    seed_configuration(CONFIGURATION_KEY, code)
    return recorded() or code


def system_language(configured: str | None) -> str | None:
    """The system's language: ``configured`` (``ontology.yaml``'s
    ``language``) when given, else the recorded one, else ``None``."""
    return configured or recorded()


# region The generator's language

_writing: str | None = None


@contextmanager
def writing(code: str | None) -> Iterator[None]:
    """Write what the generator writes in the language ``code`` in the
    block, in every thread: :func:`instruction` says so."""
    global _writing
    before, _writing = _writing, code
    try:
        yield
    finally:
        _writing = before


def instruction(what: str, rest: str = "") -> str:
    """The sentence a generator's prompt ends with that says in which
    language to write ``what`` (``each description``), followed by
    ``rest``; empty when the language is English or unknown, the prompts'
    own."""
    code = _writing
    if not code or code == "en":
        return ""
    return f"\n\nWrite {what} in {name(code)} ({code}){rest}."


# endregion
