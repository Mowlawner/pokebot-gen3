"""Profile the trainer-readiness search offline (no emulator).

Usage: python tools/profile_readiness.py [scenario] [--profile]

Builds a party like run 34's (a Lv9 Treecko plus low-level captures) and runs ``assess_trainer_checkpoint`` against
a checkpoint roster, printing wall time per call and, with ``--profile``, the cProfile hot spots. Move names must
exist in modules/data/moves.json.
"""

from __future__ import annotations

import cProfile
import io
import pstats
import sys
import time
from types import SimpleNamespace

from modules.pokemon import get_move_by_name
from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon
from modules.trainer_readiness import TrainerReadinessMember, _trainer_battler, assess_trainer_checkpoint

PARTY = (
    ("Treecko", 9, ("Pound", "Leer", "Absorb")),
    ("Marill", 6, ("Tackle", "Defense Curl", "Water Gun")),
    ("Shroomish", 5, ("Tackle", "Absorb")),
    ("Zigzagoon", 4, ("Tackle", "Growl")),
    ("Poochyena", 3, ("Tackle",)),
    ("Wurmple", 2, ("Tackle", "String Shot")),
)

SCENARIOS = {
    "rival": TrainerCheckpoint(
        "bench:rival", (0, 18), "trainer:bench:rival", "Rival", (TrainerPokemon("Mudkip", 5, ("Tackle", "Growl")),)
    ),
    "grunt": TrainerCheckpoint(
        "bench:grunt",
        (24, 11),
        "trainer:bench:grunt",
        "Aqua Grunt",
        (TrainerPokemon("Poochyena", 9, ("Tackle", "Howl")),),
    ),
    "route104": TrainerCheckpoint(
        "bench:route104",
        (0, 19),
        "trainer:bench:r104",
        "Route 104 trainer",
        (
            TrainerPokemon("Wurmple", 4, ("Tackle", "String Shot")),
            TrainerPokemon("Zigzagoon", 5, ("Tackle", "Growl")),
            TrainerPokemon("Poochyena", 5, ("Tackle", "Howl")),
        ),
    ),
}


# Supervised run 1: the party that waited on Calvin (Route 102) for 20 s of wall time.
CALVIN_PARTY = (
    ("Treecko", 7, ("Pound", "Leer", "Absorb")),
    ("Poochyena", 2, ("Tackle",)),
    ("Wingull", 2, ("Growl", "Water Gun")),
    ("Zigzagoon", 3, ("Tackle", "Growl")),
)
SCENARIOS["calvin"] = TrainerCheckpoint(
    "route102:first_poochyena",
    (0, 17),
    "trainer:Route 102 (0, 17):2",
    "Calvin",
    (TrainerPokemon("Poochyena", 5, ("Tackle", "Howl")),),
)
PARTIES = {"calvin": CALVIN_PARTY}


def build_party(name: str = ""):
    members = []
    for index, (species, level, moves) in enumerate(PARTIES.get(name, PARTY)):
        battler = _trainer_battler(species, level)
        learned = tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in moves)
        members.append(
            TrainerReadinessMember(
                index,
                species,
                species,
                level,
                battler.stats.hp,
                battler.stats.hp,
                battler.stats.speed,
                learned,
                battler.stats,
            )
        )
    return tuple(members)


def run(name: str, profile: bool) -> None:
    checkpoint = SCENARIOS[name]
    party = build_party(name)
    profiler = cProfile.Profile() if profile else None
    started = time.perf_counter()
    if profiler:
        profiler.enable()
    readiness = assess_trainer_checkpoint(checkpoint, party)
    if profiler:
        profiler.disable()
    elapsed = time.perf_counter() - started
    print(
        f"{name}: {elapsed:.2f}s status={readiness.status.value} lead={readiness.lead_name} reason={readiness.reason!r}"
    )
    if profiler:
        out = io.StringIO()
        pstats.Stats(profiler, stream=out).sort_stats("cumulative").print_stats(18)
        print(out.getvalue())


if __name__ == "__main__":
    wanted = [arg for arg in sys.argv[1:] if not arg.startswith("--")] or list(SCENARIOS)
    for scenario in wanted:
        run(scenario, "--profile" in sys.argv)
