"""Notice two objectives that keep replacing each other with nothing changing, and say which one to commit to.

Supervised run 181116 spent 140k frames at one Viridian Forest tile while the frontier alternated ``prepare_brock`` and a Poké Ball pickup every
30 frames: each refresh picked one, the other's precondition then failed, the next refresh picked the other. Every step was individually
reasonable, so no per-objective failure counter ever fired. The only observable fact is the pattern itself: the same two objectives swapping while
the party's experience, the story and the badge count stay put.

It is also the general no-progress detector. Supervised run 190802 sat at one Viridian Forest tile for 13,000 frames with a single objective
(``restock_recovery_items``) re-requesting a heal that returned at once, 438 handoffs and no swap at all, so the two-objective pattern never saw it.
``stall_window`` consecutive selections with an unchanged progress key (which includes where the player stands) are a planning dead end whatever
the number of objectives; ``give_ups`` names every one of them below the one to keep.

Pure bookkeeping. The caller feeds in each selection and a progress key; the guard answers with an :class:`Oscillation` once the pattern holds,
and ``commit_to`` names the objective to keep (mandatory work first, then readiness, then opportunistic work).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

DEFAULT_WINDOW = 12
DEFAULT_MIN_SWAPS = 6
# A dead end is this many selections AND this many frames with the progress key unchanged. Selections alone are not enough: the controller selects
# every frame while a background route calculation is pending, and sixty of those is a second of ordinary waiting (seen in the offline replay).
DEFAULT_STALL_WINDOW = 60
DEFAULT_STALL_FRAMES = 1800  # half a game minute


def priority(objective_id: str | None) -> int:
    """Higher wins. Required and safety work outranks preparation, preparation outranks a hunt, a hunt outranks a pickup."""

    text = str(objective_id or "")
    if text.startswith("collect_item:"):
        return 1
    if text.startswith("obtain_encounter"):
        return 2
    if text.startswith(("prepare_", "restock_")):
        return 3
    return 4  # a story, boss or safety objective: mandatory


@dataclass(frozen=True, slots=True)
class Oscillation:
    first: str
    second: str
    swaps: int
    commit_to: str
    give_up: str | None
    kind: str = "swap"
    give_ups: tuple[str, ...] = ()

    def describe(self) -> str:
        if self.kind == "no_progress":
            objectives = ", ".join(
                repr(name) for name in sorted({self.first, self.second, *self.give_ups, self.commit_to})
            )
            return (
                f"{self.swaps} consecutive selections ({objectives}) with nothing changing: no experience, story progress or movement; "
                f"keeping {self.commit_to!r}, setting {', '.join(repr(name) for name in self.give_ups) or 'nothing'} aside"
            )
        return (
            f"{self.first!r} and {self.second!r} swapped {self.swaps} times in the last refreshes with no progress; "
            f"committing to {self.commit_to!r}, setting {self.give_up!r} aside until the campaign makes progress"
        )


class OscillationGuard:
    """Watches the selected objective at every refresh."""

    def __init__(
        self,
        window: int = DEFAULT_WINDOW,
        min_swaps: int = DEFAULT_MIN_SWAPS,
        stall_window: int = DEFAULT_STALL_WINDOW,
        stall_frames: int = DEFAULT_STALL_FRAMES,
    ) -> None:
        self.window = int(window)
        self.min_swaps = int(min_swaps)
        self.stall_window = int(stall_window)
        self.stall_frames = int(stall_frames)
        self._run_key = None
        self._run_start_frame: int | None = None
        self._run_count = 0
        self._run_objectives: dict[str, int] = {}
        self._history: deque = deque(maxlen=max(self.window, self.stall_window))

    def reset(self) -> None:
        self._history.clear()
        self._reset_run()

    def _reset_run(self) -> None:
        self._run_key = None
        self._run_start_frame = None
        self._run_count = 0
        self._run_objectives = {}

    def observe(self, objective_id: str | None, progress_key, frame: int | None = None) -> Oscillation | None:
        """Record this refresh's selection. ``None`` objectives (a terminal or empty refresh) are not selections and are ignored."""

        if objective_id is None:
            return None
        if self._history and self._history[-1][1] != progress_key:
            self._history.clear()  # something changed: whatever came before is not the same situation
        self._history.append((objective_id, progress_key))
        if self._run_count == 0 or self._run_key != progress_key:
            self._reset_run()
            self._run_key = progress_key
            self._run_start_frame = frame
        self._run_count += 1
        self._run_objectives[objective_id] = self._run_count
        return self._swap_pattern() or self._no_progress(frame)

    def _swap_pattern(self) -> Oscillation | None:
        recent = list(self._history)[-self.window :]
        if len(recent) < self.window:
            return None
        ids = [entry[0] for entry in recent]
        distinct = sorted(set(ids))
        if len(distinct) != 2:
            return None
        swaps = sum(1 for before, after in zip(ids, ids[1:]) if before != after)
        if swaps < self.min_swaps:
            return None
        first, second = distinct
        keep, drop = (first, second) if priority(first) >= priority(second) else (second, first)
        self._history.clear()
        self._reset_run()
        return Oscillation(first, second, swaps, keep, drop, "swap", (drop,))

    def _no_progress(self, frame: int | None) -> Oscillation | None:
        """Any number of objectives, an unchanged progress key for ``stall_window`` selections spanning ``stall_frames`` frames."""

        if self._run_count < self.stall_window:
            return None
        if (
            frame is not None
            and self._run_start_frame is not None
            and frame - self._run_start_frame < self.stall_frames
        ):
            return None
        distinct = sorted(self._run_objectives)
        last = max(self._run_objectives, key=self._run_objectives.get)
        # The one to keep is the highest priority (ties: the one chosen last). A lone preparation objective is the work being done, so it is kept
        # (the dead end is still on record). A lone restock, pickup or encounter hunt is optional errand work: stuck alone with nothing changing
        # it is set aside (validation run 000912: a Poké Ball pickup alone for 1801 selections was kept and stayed stuck).
        keep = max(distinct, key=lambda name: (priority(name), name == last))
        give_ups = tuple(name for name in distinct if name != keep)
        if len(distinct) == 1 and (str(keep).startswith("restock_") or priority(keep) <= 2):
            give_ups = (keep,)
        count = self._run_count
        self._history.clear()
        self._reset_run()
        return Oscillation(
            distinct[0], distinct[-1], count, keep, give_ups[0] if give_ups else None, "no_progress", give_ups
        )


__all__ = [
    "DEFAULT_MIN_SWAPS",
    "DEFAULT_STALL_FRAMES",
    "DEFAULT_STALL_WINDOW",
    "DEFAULT_WINDOW",
    "Oscillation",
    "OscillationGuard",
    "priority",
]
