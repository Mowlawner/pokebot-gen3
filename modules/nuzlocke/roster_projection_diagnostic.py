"""Log what the roster would be at the level cap and whether that roster could beat the boss (stage 3 of ``docs/boss-roster-projection-design.md``).

Diagnostic only: nothing here changes a decision. While a boss preparation runs, the party and the usable PC members are projected to the cap
(``roster_projection``) and the boss's readiness search is run on that projected roster in the background, once per distinct roster and no more often
than ``MIN_SECONDS_BETWEEN`` apart (the search costs tens of seconds of CPU). The result is one log line, ``CAMPAIGN_ROSTER_PROJECTION``, saying whether the
party alone, or the party with the PC, is projected to be ready: the question run 085045 only answered at the gym door, after the levels were spent.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

MIN_SECONDS_BETWEEN = 120.0
MAX_PC_CANDIDATES = 60

_executor: ThreadPoolExecutor | None = None
_last_key = None
_last_finished = 0.0
_in_flight = False


def reset() -> None:
    """Forget what was reported (tests, and a new campaign)."""

    global _last_key, _last_finished, _in_flight
    _last_key, _last_finished, _in_flight = None, 0.0, False


def due(now=time.monotonic) -> bool:
    """Cheap pre-check for the caller: no assessment running and the minimum pause has passed (so nothing else needs reading or resolving yet)."""

    return not _in_flight and now() - _last_finished >= MIN_SECONDS_BETWEEN


def roster_key(cap: int, members: tuple, pc_members: tuple) -> tuple:
    """Identity of a projected roster: the cap and what each projected member is (species, level, HP, speed, moves)."""

    def one(member):
        return (
            member.species,
            member.level,
            member.max_hp,
            member.speed,
            tuple(getattr(m.move, "name", None) for m in member.moves),
        )

    return (int(cap), tuple(one(m) for m in members), tuple(sorted(one(m) for m in pc_members)))


def describe_roster(members: tuple) -> str:
    return ", ".join(f"{member.species} {member.level}" for member in members) or "none"


def _assess(checkpoint, members: tuple, pc_members: tuple, cap: int) -> None:
    global _last_finished, _in_flight
    try:
        from modules.console import print_always
        from modules.trainer_readiness import assess_trainer_checkpoint

        lines = []
        for label, extra in (("party", ()), ("party+pc", pc_members)):
            if label == "party+pc" and not pc_members:
                continue
            result = assess_trainer_checkpoint(checkpoint, members, pc_candidates=extra)
            status = getattr(result.status, "value", result.status)
            lines.append(f"{label}: status={status!r} lead={result.lead_name!r} action={result.roster_action!r}")
        print_always(
            lambda: (
                "CAMPAIGN_ROSTER_PROJECTION: "
                f"checkpoint={getattr(checkpoint, 'checkpoint_id', None)!r} cap={cap} projected_party=[{describe_roster(members)}] "
                f"pc_candidates={len(pc_members)} " + "; ".join(lines)
            )
        )
    except Exception:  # a diagnostic never fails the campaign
        pass
    finally:
        _last_finished = time.monotonic()
        _in_flight = False


def report_in_background(checkpoint, cap: int | None, party, pc_pokemon, species_by_index, now=time.monotonic) -> bool:
    """Project ``party`` and ``pc_pokemon`` to ``cap`` and start the boss assessment on a worker when this roster has not been reported. Returns whether it started.

    ``party`` and ``pc_pokemon`` are live Pokémon objects read by the caller on the frame thread; the search runs on plain projected members only.
    """

    global _executor, _last_key, _in_flight
    if checkpoint is None or cap is None or _in_flight or now() - _last_finished < MIN_SECONDS_BETWEEN:
        return False
    try:
        from modules.nuzlocke.roster_projection import project_pokemon, to_readiness_member

        members, pc_members = [], []
        for index, pokemon in enumerate(party):
            member = to_readiness_member(project_pokemon(pokemon, cap, species_by_index), index)
            if member is not None:
                members.append(member)
        for offset, pokemon in enumerate(list(pc_pokemon)[:MAX_PC_CANDIDATES]):
            member = to_readiness_member(project_pokemon(pokemon, cap, species_by_index), -(offset + 1))
            if member is not None:
                pc_members.append(member)
    except Exception:
        return False
    if not members:
        return False
    key = roster_key(cap, tuple(members), tuple(pc_members))
    if key == _last_key:
        return False
    _last_key = key
    _in_flight = True
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nuzbot-rosterprojection")
    _executor.submit(_assess, checkpoint, tuple(members), tuple(pc_members), cap)
    return True
