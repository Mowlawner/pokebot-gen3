"""Over-cap Pokémon are benched, not a violation (owner, 2026-11-30).

A party member above the active leader cap does not end the campaign; it must simply not be used. This module is the one place that says who that
is, so the planners, the lead and partner choosers and the PC routine all agree:

* **benched**: a non-egg member whose level is above the active cap. It is out of every lead, switch, finisher and partner choice and is
  deposited in the PC at the next Center until beating the boss raises the cap. It is not dead; it is withdrawn again when the cap allows it.
* **forced**: every member left is benched (the others fainted, died or were never usable). A benched member may then be sent out, because a
  fight that cannot be left must be fought; a wild fight is fled every turn instead while escape is possible (see ``battle_planner``).

The cap is read from the campaign facts: there is no cap while no boss is active, and then nobody is benched. Unknown stays conservative in the
other direction here: with no readable cap nobody is benched, because benching on a guess would idle healthy members.

The pure helpers take the cap as an argument so they are testable without an emulator; ``active_level_cap`` is the live reader.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


def _level(pokemon) -> int | None:
    level = getattr(pokemon, "level", None)
    return level if isinstance(level, int) else None


def _is_egg(pokemon) -> bool:
    return bool(getattr(pokemon, "is_egg", False) or getattr(pokemon, "egg", False))


def is_over_cap(pokemon, cap: int | None) -> bool:
    """Whether ``pokemon`` is a non-egg member above ``cap`` (``False`` for no cap or an unreadable level)."""

    if cap is None or _is_egg(pokemon):
        return False
    level = _level(pokemon)
    return level is not None and level > int(cap)


def over_cap_indices(party: Iterable, cap: int | None) -> tuple[int, ...]:
    """Party positions of the members above ``cap`` (their ``party_index`` when they carry one, else their position)."""

    result = []
    for position, pokemon in enumerate(party or ()):
        if is_over_cap(pokemon, cap):
            index = getattr(pokemon, "party_index", None)
            result.append(index if isinstance(index, int) else position)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class RosterFacts:
    """Who may fight, given the cap, for one battle."""

    benched: frozenset[int]  # party positions above the cap
    active_benched: bool  # the member on the field is one of them
    usable_bench: bool  # a living, unbenched member other than the active one could be switched in
    forced: bool  # nobody usable is left, active included: only benched members remain


def roster_facts(
    party: Iterable,
    active_index: int | None,
    cap: int | None,
    *,
    is_dead=lambda pokemon: False,
    benched_identities=None,
    identity_of=lambda pokemon: None,
) -> RosterFacts:
    """The roster facts for a battle whose active member sits at ``active_index``.

    A member counts as usable when it is a living, non-egg, not-dead member at or under the cap. ``is_dead`` lets the caller exclude Nuzlocke-dead
    members that the ROM still lists (a Center heals them).

    ``benched_identities`` fixes who is benched for the whole battle: the level cap exists so the party ENTERS the fight under it (owner,
    2026-11-30), so a member that levels up mid-fight stays usable, and one that entered over the cap stays benched. Without it the current
    levels decide.
    """

    benched = set()
    usable_bench = False
    active_usable = False
    for position, pokemon in enumerate(party or ()):
        if _is_egg(pokemon):
            continue
        if benched_identities is not None:
            identity = identity_of(pokemon)
            over = identity is not None and identity in benched_identities
        else:
            over = is_over_cap(pokemon, cap)
        if over:
            benched.add(position)
        alive = getattr(pokemon, "current_hp", 0) > 0 and not is_dead(pokemon)
        if over or not alive:
            continue
        if position == active_index:
            active_usable = True
        else:
            usable_bench = True
    return RosterFacts(
        benched=frozenset(benched),
        active_benched=active_index in benched,
        usable_bench=usable_bench,
        forced=not (active_usable or usable_bench),
    )


def has_usable_member(party: Iterable, cap: int | None, *, is_dead=lambda pokemon: False) -> bool:
    """Whether any non-egg, not-dead member is at or under ``cap`` (health is ignored: a Center restores it)."""

    return any(
        not _is_egg(pokemon) and not is_over_cap(pokemon, cap) and not is_dead(pokemon)
        for pokemon in (party or ())
        if _level(pokemon) is not None
    )


# -- the live readers ----------------------------------------------------------------------------------------------------------


def active_level_cap() -> int | None:
    """The cap of the boss now being worked toward, or ``None`` (rule off, no active boss, or facts not readable)."""

    try:
        from modules.context import context
        from modules.nuzlocke.campaign_controller import runtime_campaign_state
        from modules.nuzlocke.campaign_state import FactStatus
        from modules.nuzlocke.level_cap import assess_level_cap
        from modules.nuzlocke.rule_config import CampaignRuleId
        from modules.pokemon_party import get_party

        runtime = getattr(context, "nuzlocke_runtime", None)
        if runtime is None:
            return None
        rule_config = getattr(runtime, "rule_config", None)
        if rule_config is not None and not rule_config.is_enabled(CampaignRuleId.LEVEL_CAP):
            return None
        assessment = assess_level_cap(runtime_campaign_state().campaign_facts, get_party())
        return assessment.level_cap if assessment.status is FactStatus.KNOWN else None
    except Exception:  # an unreadable cap must never stop a battle decision
        return None


def nuzlocke_dead(pokemon) -> bool:
    """Whether the Nuzlocke record lists this Pokémon as dead (the ROM may still show it after a Center heal)."""

    try:
        from modules.battle_strategies.nuzlocke_level_balancing import _nuzlocke_dead_identities
        from modules.nuzlocke.identity import PokemonIdentity

        identity = PokemonIdentity.from_pokemon(pokemon)
        return identity is not None and identity in _nuzlocke_dead_identities()
    except Exception:
        return False


def begin_battle_roster() -> None:
    """Record who is over the cap as a battle begins; the planners then bench exactly those members until it ends.

    Run 73: Arturo reached L16 by knocking out Roxanne's first Geodude, was benched on the spot by the live level, and the fight went on without
    him. The cap is about who ENTERS the fight (owner, 2026-11-30); a level gained during it changes nothing.
    """

    from modules.context import context

    try:
        from modules.nuzlocke.identity import PokemonIdentity
        from modules.pokemon_party import get_party

        cap = active_level_cap()
        context.battle_benched_identities = frozenset(
            identity
            for pokemon in get_party()
            if is_over_cap(pokemon, cap) and (identity := PokemonIdentity.from_pokemon(pokemon)) is not None
        )
    except Exception:
        context.battle_benched_identities = None  # unreadable: fall back to the live levels


def end_battle_roster() -> None:
    from modules.context import context

    context.battle_benched_identities = None


def live_roster_facts(party: Iterable, active_index: int | None) -> RosterFacts:
    """``roster_facts`` with the live cap and dead record, and the members benched when this battle began (if one is in progress)."""

    from modules.context import context

    frozen = getattr(context, "battle_benched_identities", None)
    if frozen is not None:
        from modules.nuzlocke.identity import PokemonIdentity

        return roster_facts(
            party,
            active_index,
            None,
            is_dead=nuzlocke_dead,
            benched_identities=frozen,
            identity_of=PokemonIdentity.from_pokemon,
        )
    return roster_facts(party, active_index, active_level_cap(), is_dead=nuzlocke_dead)


def is_benched(pokemon) -> bool:
    """Whether ``pokemon`` is above the live cap."""

    return is_over_cap(pokemon, active_level_cap())


def declare_run_lost_if_boss_unusable(objective_id: str | None) -> bool:
    """For a boss objective: lose the run when nobody left in the party is at or under the cap. Returns whether the run was declared lost.

    Owner, 2026-11-30: "if no party member is usable for the boss, you gotta restart the run". Only the party is looked at; a member that is
    over the cap is benched, one that died stays dead, and health is ignored because a Center restores it.
    """

    try:
        from modules.context import context
        from modules.nuzlocke.readiness_diagnostics import _is_boss_objective
        from modules.pokemon_party import get_party

        if not _is_boss_objective(objective_id):
            return False
        cap = active_level_cap()
        if cap is None:
            return False
        if has_usable_member(get_party(), cap, is_dead=nuzlocke_dead):
            return False
        runtime = getattr(context, "nuzlocke_runtime", None)
        if runtime is None:
            return False
        runtime.declare_run_lost("no_member_under_the_level_cap_for_the_boss")
        from modules.console import print_always

        print_always(
            lambda: (
                "CAMPAIGN_BOSS_UNUSABLE_PARTY: "
                f"objective={objective_id!r} cap={cap!r} action='declare the run lost: every member is above the cap or dead'"
            )
        )
        return True
    except Exception:  # the check must never stop a battle decision; a missed check is caught again at battle entry
        return False
