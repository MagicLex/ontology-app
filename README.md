<!--
SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
SPDX-License-Identifier: Apache-2.0
-->

# Ontology app for Hopsworks

The application behind the Hopsworks `ontology` factory. It builds a business ontology over the feature groups of a Hopsworks project (terms and their synonyms, which columns mean the same thing, which spellings name the same entity, what is personal data, how tables relate, and where each fact came from) and answers questions about the project's data through the Hopsworks semantic layer.

It runs inside a Hopsworks project: the API and the web UI are one Python app (`auto_ontology.hopsworks.launch.app`), and ingest, compile, embed, reset and resolve are Hopsworks jobs (`auto_ontology/jobs`). The ontology is a relate graph store with a relate vectors store beside it, the app's RonDB tables hold its operational state, chat transcripts are files in HopsFS, and identity comes from the Hopsworks app proxy. A system is built by the factory, which follows the `hops-ontology` skill of the Hopsworks Python client.

What changed, release by release, with the benchmark results, is in [RELEASE_NOTES.md](./RELEASE_NOTES.md). How the code is organised, and the rules for changing it, are in [CLAUDE.md](./CLAUDE.md).

## Development

| Command | What it does |
|---|---|
| `uv sync --extra kumo` | The Python environment |
| `make ndb-up` | A local MySQL NDB Cluster for the operational tables and the graph's history (port 33306), and the sample databases the tests use |
| `make test` | The Python suite |
| `uv run ruff check auto_ontology/ && uv run ruff format --check auto_ontology/` | Lint and format |
| `cd frontend && pnpm install && pnpm build` | The web UI |
| `uv run python -m dev_tools.generate_backend_openapi` | The committed OpenAPI file, after a route or its docstring changes |

A new checkout also needs `dev_tools/fixtures/sql/chinook.sqlite` (built by `make ndb-up`) and the `relate` binary in `dev_tools/bin/`.

## Origin and license

This project is derived from [NVIDIA Auto-Ontology](https://github.com/NVIDIA/auto-ontology) and is licensed under the Apache License, Version 2.0: see [LICENSE](./LICENSE) and [NOTICE](./NOTICE). Files that carry NVIDIA's copyright header originate in that project.
