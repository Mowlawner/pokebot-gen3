"""Per-member training targets during a mounted preparation: who is blocked from taking part, and who should lead.

The no-overleveling plan (``training_plan``) gives some party members a target level. Experience goes to every member that
takes part in a fight, so during preparation:

* a planned member at or above its target must not be brought in by an optional decision (an EXP-tag partner, the
  level-balance swap, a training rotation partner). Safety switches are NOT blocked here: a faint is worse than a level,
  and those are decided by the battle planner, which logs them;
* the lead should be the planned trainee that is still below its target and can safely fight this map on its own,
  the one with the largest deficit (the schedule's rule once every trainee can train alone).

Everything is pure: the party, the targets (by Pokémon identity) and the safety check are parameters.
"""

from __future__ import annotations

from typing import Callable, Mapping

from modules.nuzlocke.training_schedule import exp_room_at_target, may_participate


def blocked_party_indices(party, targets: Mapping, *, identity_of: Callable) -> tuple[int, ...]:
    """Slots of planned members that have reached their target and so must not take part in optional participation."""

    if not targets:
        return ()
    blocked = []
    for index, pokemon in enumerate(party or ()):
        if getattr(pokemon, "is_egg", False):
            continue
        try:
            identity = identity_of(pokemon)
        except Exception:  # an unreadable Pokémon is not blocked by a target it cannot be matched to
            continue
        target = targets.get(identity)
        if target is not None and not may_participate(
            int(getattr(pokemon, "level", 0)), int(target), exp_room_at_target(pokemon, target)
        ):
            blocked.append(index)
    return tuple(blocked)


def training_partners(
    trainee, party, targets: Mapping | None, *, identity_of: Callable, living_only: bool = True
) -> list:
    """The members that may help ``trainee`` train: living, not the trainee itself, and not blocked at their own target.

    A member at its target must not take part at all (it would be leveled past it), so it cannot be a partner. Every place that
    asks "can a partner take the hit for this trainee" builds its partner list here; run 25's loop, ranking and approach choice
    each built their own and disagreed.
    """

    from modules.nuzlocke.benching import active_level_cap, is_over_cap

    cap = active_level_cap()  # a member above the level cap is benched (owner, 2026-11-30): never a partner
    members = [
        pokemon
        for pokemon in party or ()
        if not getattr(pokemon, "is_egg", False)
        and (not living_only or int(getattr(pokemon, "current_hp", 0) or 0) > 0)
        and not is_over_cap(pokemon, cap)
    ]
    try:
        trainee_identity = identity_of(trainee)
    except Exception:  # an unreadable Pokémon cannot be matched: fall back to object identity
        trainee_identity = None
    blocked_slots = set(blocked_party_indices(party, targets or {}, identity_of=identity_of))
    blocked = set()
    for index, pokemon in enumerate(party or ()):
        if index in blocked_slots:
            try:
                blocked.add(identity_of(pokemon))
            except Exception:
                continue
    partners = []
    for pokemon in members:
        try:
            identity = identity_of(pokemon)
        except Exception:
            identity = None
        if pokemon is trainee or (identity is not None and identity == trainee_identity):
            continue
        if identity is not None and identity in blocked:
            continue
        partners.append(pokemon)
    return partners


def desired_trainee_index(
    party,
    targets: Mapping,
    encounters,
    *,
    identity_of: Callable,
    health: Callable,
    assisted: Callable | None = None,
) -> int | None:
    """The slot that should lead the preparation now, or ``None`` when nobody planned can (done, or none is safe here).

    A planned member below its target that is alive and can fight this map alone at full HP (``health(member, encounters)``
    reports ``viable_when_healed``); the largest deficit wins, the lowest slot breaks ties.

    When nobody can train alone, ``assisted(member, index)`` decides which member may lead anyway: one that survives an entry hit
    and has a finisher with room, so the training rotation can run (the lead leaves, bench members share the fight, the finisher
    ends it). Supervised run 14 had no such fallback: the starter led and finished every fight, so the bench never took part.
    """

    def pick(viable):
        best = None
        for index, pokemon in enumerate(party or ()):
            if getattr(pokemon, "is_egg", False) or int(getattr(pokemon, "current_hp", 0)) <= 0:
                continue
            try:
                target = targets.get(identity_of(pokemon))
            except Exception:
                continue
            level = int(getattr(pokemon, "level", 0))
            if target is None or level >= int(target):
                continue
            if not viable(pokemon, index):
                continue
            key = (int(target) - level, -index)
            if best is None or key > best[0]:
                best = (key, index)
        return None if best is None else best[1]

    independent = pick(lambda pokemon, _index: health(pokemon, encounters).viable_when_healed)
    if independent is not None or assisted is None:
        return independent
    return pick(assisted)


def plan_complete(party, targets: Mapping, *, identity_of: Callable) -> bool:
    """Whether every living planned member has reached its target (and at least one is planned and alive)."""

    seen = False
    for pokemon in party or ():
        if getattr(pokemon, "is_egg", False) or int(getattr(pokemon, "current_hp", 0)) <= 0:
            continue
        try:
            target = targets.get(identity_of(pokemon))
        except Exception:
            continue
        if target is None:
            continue
        seen = True
        if int(getattr(pokemon, "level", 0)) < int(target):
            return False
    return seen


__all__ = ["blocked_party_indices", "desired_trainee_index", "plan_complete"]
