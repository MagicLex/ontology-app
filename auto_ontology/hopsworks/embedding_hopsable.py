# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Embeddings from Hopsable's platform embedding deployments
(``embedding.mode: hopsable``).

``hopsworks_agents.embed`` makes the call: OpenAI's embeddings body inside
KServe's envelope, ``{"instances": [{"model": ..., "input": [...]}]}``, to the
query deployment (``embedder``, 8 texts a call) or the build deployment
(``embedderbuild``, 64 texts a call), as the process's own login, with the
deployments' 429 waits inside its own deadline. Both serve the same model, so
their vectors are the same. The texts go without a ``query: ``/``passage: ``
prefix, as Hopsable's other callers send them.

A failed call is raised as the OpenAI client's error for the same HTTP status
when there is one (:func:`embedding_deployment._as_openai_error`), so the
callers of :func:`auto_ontology.utils.embedding.embed_texts` classify it as
they classify an endpoint's.
"""

from __future__ import annotations

from typing import Literal

from auto_ontology.hopsworks.embedding_deployment import _as_openai_error


def embed(
    texts: list[str], input_type: Literal["passage", "query"]
) -> list[list[float]]:
    """One vector per text of ``texts``, in order: a single query from the
    query deployment, anything else from the build deployment."""
    from hopsworks_agents import embed as platform

    single = input_type == "query" and len(texts) == 1
    project, deployment, _ = platform.endpoint(build=not single)
    try:
        return (
            [platform.embed_query(texts[0])] if single else platform.embed_texts(texts)
        )
    except platform.EmbedError as exc:
        # A status the deployment answered maps to the OpenAI client's error;
        # a deadline spent on 429s stays an EmbedError, which callers retry.
        mapped = _as_openai_error(exc, deployment, f"{project}/{deployment}")
        if mapped is exc:
            raise
        raise mapped from exc
