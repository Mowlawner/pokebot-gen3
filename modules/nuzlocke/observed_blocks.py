"""Learn which map connections are closed from what happens when the bot tries them.

Nothing here knows any map, flag, or script. A step that the avatar is supposed to take, which ends in a
field script (dialogue, a forced push-back) and leaves the avatar where it started, is *evidence* that the
step is blocked. Seeing the same step end that way repeatedly, without the avatar ever leaving the map,
turns the evidence into a learned block on that map connection.

These are observations, not campaign facts (see AGENTS.md): each is keyed to the campaign-fact snapshot at
the time, stays conservative when that snapshot is unavailable, and is dropped (recorded as lifted, with the
campaign facts that changed since) when the snapshot changes, so the bot probes again once the world moved
on. The changed facts are the bot's best observed explanation of what opened the way, and a candidate
objective for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

# Same step ends in a script this many times, with no departure from the map in between.
BLOCK_AFTER_REPEATS = 3


@dataclass(slots=True)
class _Attempt:
    map_id: Any
    count: int = 0
    goal_map: Any = None


@dataclass(frozen=True, slots=True)
class ObservedBlock:
    """A learned closed map connection."""

    from_map: Any
    to_map: Any
    step: tuple
    repeats: int
    signature: Any
    facts: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class LiftedBlock:
    block: ObservedBlock
    changed_facts: tuple[str, ...]


@dataclass(slots=True)
class ObservedBlockStore:
    """Per-run store of step attempts and learned blocks."""

    attempts: dict[tuple, _Attempt] = field(default_factory=dict)
    blocks: list[ObservedBlock] = field(default_factory=list)
    lifted: list[LiftedBlock] = field(default_factory=list)

    def note_script_interrupt(
        self,
        step: tuple,
        map_id: Any,
        goal_map: Any,
        *,
        signature: Any = None,
        facts: Iterable[tuple[str, Any]] = (),
    ) -> ObservedBlock | None:
        """Record that ``step`` (``(source, destination)``) ended in a script.

        Returns the learned block when this attempt makes it one, else ``None``.
        """

        attempt = self.attempts.get(step)
        if attempt is None:
            attempt = self.attempts[step] = _Attempt(map_id, 0, goal_map)
        attempt.count += 1
        if goal_map is not None:
            attempt.goal_map = goal_map
        if attempt.count < BLOCK_AFTER_REPEATS or attempt.goal_map is None:
            return None
        if any(block.step == step and block.signature == signature for block in self.blocks):
            return None
        block = ObservedBlock(
            from_map=map_id,
            to_map=attempt.goal_map,
            step=step,
            repeats=attempt.count,
            signature=signature,
            facts=tuple(facts),
        )
        self.blocks.append(block)
        return block

    def note_observed_map(self, map_id: Any) -> None:
        """The avatar is on ``map_id``: attempts recorded on any other map did not stay blocked."""

        for step in [step for step, attempt in self.attempts.items() if attempt.map_id != map_id]:
            del self.attempts[step]

    def refresh(self, signature: Any, facts: Iterable[tuple[str, Any]] = ()) -> tuple[LiftedBlock, ...]:
        """Drop blocks learned under a different snapshot and report what changed since."""

        current = dict(facts)
        lifted: list[LiftedBlock] = []
        keep: list[ObservedBlock] = []
        for block in self.blocks:
            if signature is None or block.signature is None or block.signature == signature:
                keep.append(block)
                continue
            before = dict(block.facts)
            changed = tuple(
                sorted(name for name in set(before) | set(current) if before.get(name) != current.get(name))
            )
            lifted.append(LiftedBlock(block, changed))
        self.blocks = keep
        self.lifted.extend(lifted)
        for item in lifted:
            # The step may be tried again from scratch.
            self.attempts.pop(item.block.step, None)
        return tuple(lifted)

    def route_is_blocked(self, route_maps: Iterable[Any]) -> ObservedBlock | None:
        """The learned block a route crosses, if any."""

        maps = tuple(route_maps or ())
        for source, destination in zip(maps, maps[1:]):
            for block in self.blocks:
                if block.from_map == source and block.to_map == destination:
                    return block
        return None


class NavigationBoundaryBlocked(RuntimeError):
    """A map connection was learned to be closed; the caller should fail over."""

    def __init__(self, block: ObservedBlock):
        self.block = block
        super().__init__(
            f"map connection {block.from_map!r} -> {block.to_map!r} appears closed: the step {block.step!r} ended in a "
            f"field script {block.repeats} times without leaving the map"
        )


@dataclass(frozen=True, slots=True)
class BlockExplanation:
    """What the campaign's own reviewed, source-derived facts say about a learned block."""

    requirement_id: str
    description: str
    unmet_facts: tuple[str, ...]
    unresolved: tuple[str, ...]
    # False when no campaign state was available: the requirement could not be evaluated, which is not
    # the same as nothing being unmet.
    evaluated: bool
    producer_actions: str | None
    completion_evidence: str | None
    source: str | None


def explain_block(
    block: ObservedBlock, state: Any = None, requirements: Iterable[Any] | None = None
) -> BlockExplanation | None:
    """Match a learned block to a reviewed access requirement for the map it leads into.

    The requirement carries the source-derived guard (a flag the game checks), the script that sets it
    (the producer) and the campaign fact that completes it. Whether the guard is met is evaluated from the
    live campaign facts, so the answer is "this is the Pokédex handoff" without any map-specific rule here.
    ``None`` means the block is *unexplained*: the bot observed a closed connection that no reviewed fact
    covers, which is a gap in the catalog worth reporting, not something to hide.
    """

    try:
        from .campaign_reachability import _access_requirement_blockers, _default_access_requirements

        candidates = tuple(_default_access_requirements() if requirements is None else requirements)
        for requirement in candidates:
            if getattr(requirement, "map_id", None) != block.to_map:
                continue
            provenance = dict(getattr(requirement, "provenance", ()) or ())
            blockers, unresolved = ((), ())
            if state is not None:
                blockers, unresolved = _access_requirement_blockers(state, requirement)
            return BlockExplanation(
                requirement_id=str(getattr(requirement, "requirement_id", "?")),
                description=str(getattr(requirement, "description", "")),
                unmet_facts=tuple(blockers),
                unresolved=tuple(unresolved),
                evaluated=state is not None,
                producer_actions=provenance.get("producer_actions"),
                completion_evidence=provenance.get("completion_evidence"),
                source=provenance.get("source"),
            )
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        return None
    return None


def describe_block(block: ObservedBlock, explanation: BlockExplanation | None) -> str:
    if explanation is None:
        return (
            f"{block.from_map!r} -> {block.to_map!r} closed after {block.repeats} interrupted steps; no reviewed "
            "access requirement covers it (unexplained: the catalog may be missing a gate)"
        )
    if explanation.evaluated:
        unmet = list(explanation.unmet_facts) or "none"
        unresolved = list(explanation.unresolved) or "none"
    else:
        unmet = unresolved = "unknown (campaign state unavailable)"
    return (
        f"{block.from_map!r} -> {block.to_map!r} closed after {block.repeats} interrupted steps; explained by "
        f"{explanation.requirement_id}: {explanation.description} "
        f"[unmet={unmet} unresolved={unresolved} "
        f"producer={explanation.producer_actions!r} completed_by={explanation.completion_evidence!r} "
        f"source={explanation.source!r}]"
    )


_store = ObservedBlockStore()


def get_store() -> ObservedBlockStore:
    return _store


def reset_store() -> ObservedBlockStore:
    global _store
    _store = ObservedBlockStore()
    return _store


def campaign_snapshot() -> tuple[Any, tuple[tuple[str, Any], ...]]:
    """``(signature, facts)`` of the campaign facts now, or ``(None, ())`` when unavailable."""

    try:
        from .campaign_controller import runtime_campaign_state
        from .campaign_state import FactStatus

        facts = runtime_campaign_state().campaign_facts
        pairs = []
        for name in sorted(getattr(facts, "__dataclass_fields__", {})):
            fact = getattr(facts, name, None)
            if getattr(fact, "status", None) is FactStatus.KNOWN:
                pairs.append((name, getattr(fact, "value", None)))
        return tuple(pairs), tuple(pairs)
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        return None, ()


def note_script_interrupt(step: tuple, map_id: Any, goal_map: Any) -> ObservedBlock | None:
    """Record an interrupted step with the live campaign snapshot; returns a newly learned block."""

    signature, facts = campaign_snapshot()
    return get_store().note_script_interrupt(step, map_id, goal_map, signature=signature, facts=facts)


def blocked_route(route_maps: Iterable[Any]) -> ObservedBlock | None:
    """The still-current learned block a route crosses, expiring stale ones first."""

    signature, facts = campaign_snapshot()
    store = get_store()
    for lifted in store.refresh(signature, facts):
        _announce_lifted(lifted)
    return store.route_is_blocked(route_maps)


def _announce_lifted(lifted: LiftedBlock) -> None:
    try:
        from modules.console import print_always

        block = lifted.block
        print_always(
            lambda: (
                "CAMPAIGN_OBSERVED_BLOCK_LIFTED: "
                f"{block.from_map!r} -> {block.to_map!r} learned after {block.repeats} interrupted steps; the campaign facts "
                f"changed since then: {', '.join(lifted.changed_facts) or 'none known'}"
            )
        )
    except (ImportError, RuntimeError):
        pass


__all__ = [
    "BLOCK_AFTER_REPEATS",
    "BlockExplanation",
    "LiftedBlock",
    "NavigationBoundaryBlocked",
    "ObservedBlock",
    "ObservedBlockStore",
    "blocked_route",
    "campaign_snapshot",
    "describe_block",
    "explain_block",
    "get_store",
    "note_script_interrupt",
    "reset_store",
]
