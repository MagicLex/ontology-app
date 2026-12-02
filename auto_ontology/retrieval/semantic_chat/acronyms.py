# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Which acronyms a question is given (HWORKS-3942 plan D9).

Every acronym went with every question; with hundreds read from documents
that is most of the prompt (500 acronyms took a planning prompt from 1,427
to 7,233 tokens, P0 H11). A system with :data:`MAX_ACRONYMS` acronyms or
fewer still sends them all, and asks nothing for it. Above that, a question
is given the acronyms it names, then the nearest to it by meaning (the
acronyms' vectors, :mod:`auto_ontology.vectors.render`), up to
:data:`MAX_ACRONYMS` in all.

An acronym is named when it is a word of the question: as written for a
name of two characters or fewer, which in another case is a common word
("SO", "so"), and in any case otherwise.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from auto_ontology.store.context import GraphContextError

logger = logging.getLogger(__name__)

#: Acronyms a question is given, at most: about 240 tokens at H11's 11.8 a
#: piece.
MAX_ACRONYMS = 20

_WORD = re.compile(r"[\w&/.-]+", re.UNICODE)

#: ``(question, k) -> acronym ids``, nearest first.
Nearest = Callable[[str, int], Sequence[str]]


def named(question: str, acronyms: Sequence[Mapping[str, Any]]) -> list[int]:
    """The positions in ``acronyms`` of those ``question`` names."""
    words = {word.strip(".") for word in _WORD.findall(question)}
    folded = {word.casefold() for word in words}
    found = []
    for position, acronym in enumerate(acronyms):
        name = str(acronym.get("name") or "").strip()
        if not name:
            continue
        if name in words or (len(name) > 2 and name.casefold() in folded):
            found.append(position)
    return found


def nearest_by_meaning(question: str, k: int) -> list[str]:
    """The ids of the ``k`` acronyms nearest ``question`` in the ontology's
    vectors."""
    from auto_ontology.retrieval.data_access.semantic_search import (
        search_semantic_index,
    )
    from auto_ontology.utils import get_semantic_objects_retriever
    from auto_ontology.vectors.render import ACRONYM

    hits = search_semantic_index(
        get_semantic_objects_retriever(),
        question,
        label_filter=[ACRONYM],
        per_label_k={ACRONYM: k},
    )
    return [str(hit["id"]) for hit in hits]


def select(
    question: str,
    acronyms: Sequence[Mapping[str, Any]],
    nearest: Nearest = nearest_by_meaning,
) -> list[Mapping[str, Any]]:
    """The acronyms, each with ``id``, ``name`` and ``description``, that
    ``question`` is given, in the order of ``acronyms``. A failed search by
    meaning leaves the named ones; a graph that is not bound raises."""
    if len(acronyms) <= MAX_ACRONYMS:
        return list(acronyms)
    chosen = named(question, acronyms)[:MAX_ACRONYMS]
    room = MAX_ACRONYMS - len(chosen)
    if room:
        position = {str(a.get("id")): i for i, a in enumerate(acronyms)}
        try:
            found = nearest(question, room + len(chosen))
        except GraphContextError:
            raise
        except Exception:
            logger.warning("Searching the acronyms by meaning failed", exc_info=True)
            found = []
        for acronym_id in found:
            if len(chosen) >= MAX_ACRONYMS:
                break
            index = position.get(acronym_id)
            if index is not None and index not in chosen:
                chosen.append(index)
    return [acronyms[i] for i in sorted(chosen)]


__all__ = ["MAX_ACRONYMS", "named", "nearest_by_meaning", "select"]
