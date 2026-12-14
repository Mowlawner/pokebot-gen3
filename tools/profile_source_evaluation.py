"""Profile the Route 104 trainer-source evaluation that froze supervised run 3 for 24 s per attempt (offline).

Usage: PYTHONPATH=. python tools/profile_source_evaluation.py [--profile] [--budget SECONDS] [--pokeemerald PATH]

Rebuilds the six Route 104 trainers from a pokeemerald tree and the party the bot held at the stall, then times
``assess_trainer_checkpoint`` for each source with the preparation per-source budget.
"""

from __future__ import annotations

import cProfile
import io
import pstats
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon
from modules.trainer_readiness import TrainerReadinessMember, _trainer_battler, assess_trainer_checkpoint
from modules.local_settings import pret_source_tree

TRAINERS = ("BILLY", "CINDY_1", "DARIAN", "HALEY_1", "IVAN", "WINSTON_1")
PARTY = (("Mudkip", 8), ("Poochyena", 3), ("Wurmple", 2), ("Ralts", 4), ("Marill", 4))


def default_moves(species_name: str, level: int) -> tuple[str, ...]:
    """The last four level-up moves at ``level``: what a default-moves trainer Pokémon knows."""

    species = get_species_by_name(species_name)
    entries = sorted(
        (entry for entry in species.learnset.level_up if entry.level <= level), key=lambda entry: entry.level
    )
    names = list(dict.fromkeys(entry.move.name for entry in entries))
    return tuple(names[-4:])


def read_party(root: Path, trainer: str) -> tuple[TrainerPokemon, ...]:
    text = (root / "src" / "data" / "trainers.h").read_text()
    match = re.search(rf"\[TRAINER_{trainer}\]\s*=\s*\{{.*?\.party\s*=\s*\w+\((\w+)\)", text, re.S)
    party_name = match.group(1)
    parties = (root / "src" / "data" / "trainer_parties.h").read_text()
    body = re.search(rf"{party_name}\[\]\s*=\s*\{{(.*?)\n\}};", parties, re.S).group(1)
    members = []
    for entry in re.finditer(r"\.lvl\s*=\s*(\d+),\s*\.species\s*=\s*SPECIES_(\w+)", body):
        name = entry.group(2).replace("_", " ").title().replace("Mr ", "Mr. ")
        members.append(TrainerPokemon(name, int(entry.group(1)), default_moves(name, int(entry.group(1)))))
    return tuple(members)


def build_party():
    members = []
    for index, (species, level) in enumerate(PARTY):
        battler = _trainer_battler(species, level)
        learned = tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in default_moves(species, level))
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


def main() -> None:
    root = Path(
        next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--pokeemerald=")), str(pret_source_tree("emerald")))
    )
    budget = float(next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--budget=")), 6.0))
    party = build_party()
    profiler = cProfile.Profile() if "--profile" in sys.argv else None
    total = 0.0
    for trainer in TRAINERS:
        roster = read_party(root, trainer)
        checkpoint = TrainerCheckpoint(f"route104:{trainer}", (0, 19), f"trainer:{trainer}", trainer, roster)
        started = time.perf_counter()
        if profiler:
            profiler.enable()
        readiness = assess_trainer_checkpoint(checkpoint, party, time_budget_seconds=budget)
        if profiler:
            profiler.disable()
        elapsed = time.perf_counter() - started
        total += elapsed
        roster_text = ", ".join(f"{p.species} Lv{p.level}" for p in roster)
        print(
            f"{trainer:10s} {elapsed:6.2f}s status={readiness.status.value:8s} [{roster_text}] {readiness.reason[:70]!r}"
        )
    print(f"total {total:.2f}s (budget {budget}s per source)")
    if profiler:
        out = io.StringIO()
        pstats.Stats(profiler, stream=out).sort_stats("tottime").print_stats(14)
        print(out.getvalue()[:3500])


if __name__ == "__main__":
    main()
