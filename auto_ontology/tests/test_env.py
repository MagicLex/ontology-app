# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from auto_ontology import env


def test_load_env_reads_the_env_file_at_the_repo_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded: list[Path] = []
    dotenv = types.ModuleType("dotenv")
    dotenv.load_dotenv = loaded.append  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "dotenv", dotenv)

    env.load_env()

    assert loaded == [env._repo_root / ".env"]


def test_load_env_does_nothing_without_python_dotenv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # None in sys.modules makes the import raise ImportError.
    monkeypatch.setitem(sys.modules, "dotenv", None)

    env.load_env()
