# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Chat as a query of the system's semantic project (plans D42, D43).

A question, once the follow-up rewrite, the custom prompts, the acronyms and
the entity phase have run as before, is answered in these steps:

1. Retrieval (:mod:`.retrieve`): metrics, Terms, column attributes and saved
   questions by meaning and by name, and from them the tables, their
   columns' group-bys and the metrics that read them, from the graph's
   mirror of the served build. A named entity's column gives its group-by.
2. Names (:mod:`.gateway`): each candidate metric's group-bys from the
   gateway, one metric per call, cached per build and metric. Names are the
   gateway's, never composed.
3. One structured-output call on the strong model (:mod:`.plan`): a metric
   query, a listing, "no metric fits" with a drafted metric, "no dimension
   or join for this", or an answer about the ontology itself.
4. The names are checked and the query planned with ``sql()``; a refusal
   is given back to the model for at most three repairs. A drafted metric
   the app or the layer refuses is repaired too; when the repair gives
   neither a query nor a draft, the answer is ``refused`` and says why no
   metric could be drafted.
5. ``execute()`` as the app's login; the rows, the planned SQL, the build
   and whether the result was cut or came from a cache or an export are the
   gateway's own answer.

A drafted metric (:mod:`.drafts`) is validated as an unsaved file, stored in
RonDB and confirmed by its asker through the app's draft routes. Nothing
here writes SQL of its own or reads a source.
"""

from auto_ontology.retrieval.semantic_chat.chat import (
    Question,
    SemanticChat,
    configured,
)

__all__ = ["Question", "SemanticChat", "configured"]
