# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""No cycle in ``IS_A`` or in ``PART_OF`` (HWORKS-3942 plan D5): a statement
that would close one is refused, the later statement, so what the graph
already holds stands."""

from __future__ import annotations

from collections.abc import Iterable, Sequence


def kept(
    existing: Iterable[tuple[str, str]], new: Sequence[tuple[str, str]]
) -> list[bool]:
    """For each ``(source, target)`` of ``new``, in order, whether it can be
    added to ``existing`` and the ones of ``new`` kept before it without a
    cycle; a statement of a Term about itself never can."""
    targets: dict[str, set[str]] = {}
    for source, target in existing:
        targets.setdefault(source, set()).add(target)
    out: list[bool] = []
    for source, target in new:
        if source == target or _reaches(targets, target, source):
            out.append(False)
            continue
        targets.setdefault(source, set()).add(target)
        out.append(True)
    return out


def _reaches(targets: dict[str, set[str]], start: str, goal: str) -> bool:
    seen = {start}
    stack = [start]
    while stack:
        for following in targets.get(stack.pop(), ()):
            if following == goal:
                return True
            if following not in seen:
                seen.add(following)
                stack.append(following)
    return False
