# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What is left of the mount step: the data source lookup and the store's
record of the ``pii`` keywords the ontology set."""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest

from auto_ontology.hopsworks.mount import Mount
from auto_ontology.hopsworks.mounting import StoredMarks, data_source


def test_a_data_source_that_does_not_exist_is_refused() -> None:
    fs = SimpleNamespace(
        get_data_source=lambda name: SimpleNamespace(storage_connector=None)
    )

    with pytest.raises(LookupError, match="'gone'"):
        data_source(fs, "gone")


def test_which_pii_keywords_are_the_ontologys_is_kept_in_the_store() -> None:
    if not os.environ.get("MYSQL_USER"):
        pytest.skip("MYSQL_* not set")
    marks = StoredMarks()
    mount = Mount(f"orders_{uuid.uuid4().hex[:8]}", 2, True, {})

    assert not marks.ours(mount)
    marks.record(mount, True)
    assert marks.ours(mount)
    assert not marks.ours(Mount(mount.name, 3, True, {}))
    marks.record(mount, False)
    assert not marks.ours(mount)
