# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Data-access helpers of the chat and entity-coverage pipelines.

* :mod:`semantic_search` — vector search primitives.
* :mod:`graph_schemas` — schema / table / node lookups in the store.

Call sites import from the specific submodule (no re-exports here) so the
dependencies of every consumer remain explicit.
"""
