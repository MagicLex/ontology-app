# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Documents as a source of the ontology (HWORKS-3942).

The documents job (:mod:`auto_ontology.jobs.documents`) reads the files
``ontology.yaml``'s ``documents`` entries name (:mod:`.sources`), each into
one shape whatever its format (:mod:`.reader`), splits them into passages
that keep their place (:mod:`.splitter`), reads the pages without a text
layer with a vision model when asked (:mod:`.scan`), and keeps the passages,
embedded, in the system's feature groups (:mod:`.store`), where chat finds
them. Then it takes out of them what the ontology gets (:mod:`.extraction`):
data dictionaries in code (:mod:`.dictionary`), terms, acronyms, processes,
business rules and how terms relate by the model (:mod:`.extract`), each
item kept only when its quote is in its passage (:mod:`.quotes`), terms
matched with the system's (:mod:`.matching`), and written to the graph
(:mod:`.writes`, :mod:`auto_ontology.dal.documents`).
"""
