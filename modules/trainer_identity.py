"""Two spellings, one trainer: compare trainer affordance ids by map and local object id, not by their text.

Live objects spell the map as a tuple (``trainer:(24, 11):10``) while the static ROM templates the navigation world adds for
trainers outside the camera spell it with the map's name (``trainer:Petalburg Woods (24, 11):10``); the checkpoint registry uses
the tuple spelling. An ``EngageTrainer`` goal built from the registry id never matched the world's static trigger for the same
trainer, so promoting an out-of-camera route trainer (supervised run 11: James) produced a goal nothing could reach.

No imports from the rest of the project, so every layer can use it.
"""

from __future__ import annotations

import re
from functools import lru_cache

_TRAINER_AFFORDANCE_PATTERN = re.compile(r"^trainer:.*?\(\s*(\d+)\s*,\s*(\d+)\s*\):(\d+)$")


@lru_cache(maxsize=8192)
def _parse_trainer_affordance_text(text: str) -> tuple[tuple[int, int], int] | None:
    match = _TRAINER_AFFORDANCE_PATTERN.match(text)
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2))), int(match.group(3))


def parse_trainer_affordance(trainer_affordance_id: str | None) -> tuple[tuple[int, int], int] | None:
    """``((map group, map number), local object id)`` from either spelling of a trainer affordance id, else ``None``.

    Cached: a trainer-goal search compares ids on every node it expands (``GoalAwareNavigator._satisfies``), and the stall sampler had it as
    the hot frame of a minutes-long search.
    """

    return _parse_trainer_affordance_text(str(trainer_affordance_id or ""))


def trainer_ids_match(left: str | None, right: str | None) -> bool:
    """Whether two trainer affordance ids name the same trainer (identical, or the same map and local object id)."""

    if left is None or right is None:
        return False
    if left == right:
        return True
    parsed = parse_trainer_affordance(left)
    return parsed is not None and parsed == parse_trainer_affordance(right)


def canonical_trainer_id(trainer_affordance_id: str | None) -> str | None:
    """The one spelling used for storing and looking up a trainer: ``trainer:(map group, map number):local id``.

    Either spelling of the same trainer maps to the same string, so it can be a dict key or set member without a matcher (supervised run 60
    declined Karen 58 times in 56 frames because a decline stored under ``trainer:Route 116 (0, 31):17`` was looked up as ``trainer:(0, 31):17``).
    Ids that do not parse (test doubles, non-trainer affordances) are returned unchanged. Names are display text and are not part of the identity.
    """

    if trainer_affordance_id is None:
        return None
    parsed = parse_trainer_affordance(trainer_affordance_id)
    if parsed is None:
        return trainer_affordance_id
    (group, number), local_id = parsed
    return f"trainer:({group}, {number}):{local_id}"


class TrainerKeyedDict(dict):
    """A dict whose trainer-id keys are compared by identity, not spelling. A drop-in for ``{}`` wherever ids cross layers."""

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.update(*args, **kwargs)

    @staticmethod
    def _key(key):
        return canonical_trainer_id(key) if isinstance(key, str) else key

    def __setitem__(self, key, value):
        super().__setitem__(self._key(key), value)

    def __getitem__(self, key):
        return super().__getitem__(self._key(key))

    def __delitem__(self, key):
        super().__delitem__(self._key(key))

    def __contains__(self, key):
        return super().__contains__(self._key(key))

    def get(self, key, default=None):
        return super().get(self._key(key), default)

    def pop(self, key, *default):
        return super().pop(self._key(key), *default)

    def setdefault(self, key, default=None):
        return super().setdefault(self._key(key), default)

    def update(self, *args, **kwargs):
        for key, value in dict(*args, **kwargs).items():
            self[key] = value


class TrainerIdSet(set):
    """A set of trainer ids compared by identity, not spelling."""

    def __init__(self, items=()):
        super().__init__()
        self.update(items)

    @staticmethod
    def _key(item):
        return canonical_trainer_id(item) if isinstance(item, str) else item

    def add(self, item):
        super().add(self._key(item))

    def discard(self, item):
        super().discard(self._key(item))

    def remove(self, item):
        super().remove(self._key(item))

    def __contains__(self, item):
        return super().__contains__(self._key(item))

    def update(self, *others):
        for other in others:
            for item in other:
                self.add(item)


__all__ = [
    "TrainerIdSet",
    "TrainerKeyedDict",
    "canonical_trainer_id",
    "parse_trainer_affordance",
    "trainer_ids_match",
]
