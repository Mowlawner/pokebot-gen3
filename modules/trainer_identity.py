"""Two spellings, one trainer: compare trainer affordance ids by map and local object id, not by their text.

Live objects spell the map as a tuple (``trainer:(24, 11):10``) while the static ROM templates the navigation world adds for
trainers outside the camera spell it with the map's name (``trainer:Petalburg Woods (24, 11):10``); the checkpoint registry uses
the tuple spelling. An ``EngageTrainer`` goal built from the registry id never matched the world's static trigger for the same
trainer, so promoting an out-of-camera route trainer (supervised run 11: James) produced a goal nothing could reach.

No imports from the rest of the project, so every layer can use it.
"""

from __future__ import annotations

import re

_TRAINER_AFFORDANCE_PATTERN = re.compile(r"^trainer:.*?\(\s*(\d+)\s*,\s*(\d+)\s*\):(\d+)$")


def parse_trainer_affordance(trainer_affordance_id: str | None) -> tuple[tuple[int, int], int] | None:
    """``((map group, map number), local object id)`` from either spelling of a trainer affordance id, else ``None``."""

    match = _TRAINER_AFFORDANCE_PATTERN.match(str(trainer_affordance_id or ""))
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2))), int(match.group(3))


def trainer_ids_match(left: str | None, right: str | None) -> bool:
    """Whether two trainer affordance ids name the same trainer (identical, or the same map and local object id)."""

    if left is None or right is None:
        return False
    if left == right:
        return True
    parsed = parse_trainer_affordance(left)
    return parsed is not None and parsed == parse_trainer_affordance(right)


__all__ = ["parse_trainer_affordance", "trainer_ids_match"]
