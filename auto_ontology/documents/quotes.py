# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The quote check (HWORKS-3942 plan D5): an extracted item is kept only
when its quote occurs in the text of the passage it cites, compared with
every run of white space as one space, and holds no personal identifier.

The passages were stored with their identifiers replaced
(:mod:`auto_ontology.pii_detection.text`), so a quote found in one holds a
placeholder where an identifier was; one that holds an identifier itself
was not copied from a stored passage, and is dropped all the same.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from functools import lru_cache

from auto_ontology.pii_detection.text import find

#: Why an item was dropped, as the run report counts them.
NO_PASSAGE = "no such passage"
NOT_IN_PASSAGE = "quote not in its passage"
PERSONAL = "quote holds a personal identifier"
EMPTY = "no quote"

_SPACES = re.compile(r"\s+")


@lru_cache(maxsize=4096)
def normalised(text: str) -> str:
    """``text`` with each run of white space one space, and none at either
    end. Cached: a dictionary's rows are each looked for in the same few
    passages."""
    return _SPACES.sub(" ", text).strip()


def problem(
    quote: str,
    passage_id: str,
    passages: Mapping[str, str],
    role_words: Iterable[str] = (),
) -> str | None:
    """Why the quote cannot stand, or ``None`` when it can: ``passages``
    maps a passage id to its stored text."""
    wanted = normalised(quote)
    if not wanted:
        return EMPTY
    text = passages.get(passage_id)
    if text is None:
        return NO_PASSAGE
    if wanted not in normalised(text):
        return NOT_IN_PASSAGE
    if find(wanted, role_words):
        return PERSONAL
    return None


def locate(
    quote: str, passages: Mapping[str, str], preferred: Iterable[str] = ()
) -> str | None:
    """The id of a passage whose text holds ``quote``, one of ``preferred``
    first; ``None`` when none does."""
    wanted = normalised(quote)
    if not wanted:
        return None
    ordered = [*preferred, *passages]
    for passage_id in dict.fromkeys(ordered):
        text = passages.get(passage_id)
        if text is not None and wanted in normalised(text):
            return passage_id
    return None
