"""Show what ``modules/move_ranking.py`` would decide for a move-learning prompt, offline, against a pool you describe.

Usage: PYTHONPATH=. python tools/move_ranking_report.py

The built-in cases reproduce supervised run 221604's prompt (Henry the Beautifly learning Absorb with Tackle, String Shot, Poison Sting and
Harden) against the opponents the bot used (a lone Poochyena L11) and against the opponents it should have used (Roxanne's roster and the
wild tables ahead), with and without teammates that already cover Grass. Nothing is written anywhere.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

from modules import move_ranking as mr
from modules import trainer_readiness as readiness
from modules.pokemon import get_move_by_name, get_species_by_name


def fighter(name: str, level: int) -> mr.Fighter:
    species = get_species_by_name(name)
    stats = readiness._neutral_stats(species, level)
    return mr.Fighter(name, tuple(species.types), level, int(stats.hp), stats, species)


def likely_moves(name: str, level: int) -> tuple:
    species = get_species_by_name(name)
    known = [entry.move for entry in species.learnset.level_up if entry.level <= level]
    unique: list = []
    for move in known:
        if all(move.name != other.name for other in unique):
            unique.append(move)
    return tuple(unique[-4:])


def opponent(label: str, name: str, level: int, weight: float = 1.0, heavy: bool = False, moves=None) -> mr.Opponent:
    chosen = tuple(get_move_by_name(n) for n in moves) if moves else likely_moves(name, level)
    return mr.Opponent(label, fighter(name, level), chosen, weight, heavy)


def moves(*names: str) -> tuple:
    return tuple(SimpleNamespace(**vars(get_move_by_name(name))) for name in names)


def show(title: str, existing, new_name: str, me: mr.Fighter, pool, others=()) -> None:
    new_move = get_move_by_name(new_name)
    ranking = mr.choose_replacement(existing, new_move, me, pool, readiness._damage_range, others=others)
    print(f"\n== {title}")
    print("  pool:", ", ".join(f"{o.label}(w={o.weight:g}{',boss' if o.heavy else ''})" for o in pool))
    print("  protected slots:", [existing[i].name for i in ranking.protected])
    for item in ranking.evaluations:
        print("  ", item.summary())
    print("  DECISION:", ranking.replacement_index, "-", ranking.reason)


def main() -> int:
    me = fighter("Beautifly", 10)
    current = moves("Tackle", "String Shot", "Poison Sting", "Harden")
    grunt = opponent("Poochyena L11 (Rusturf grunt)", "Poochyena", 11, 1.0, moves=("Tackle", "Howl", "Sand-attack"))
    boss = [
        opponent("Roxanne Geodude L14", "Geodude", 14, 1.0, True),
        opponent("Roxanne Geodude L14 (2)", "Geodude", 14, 1.0, True),
        opponent("Roxanne Nosepass L15", "Nosepass", 15, 1.0, True),
    ]
    wild = [
        opponent("wild Zigzagoon L5", "Zigzagoon", 5, 0.4),
        opponent("wild Wingull L5", "Wingull", 5, 0.3),
        opponent("wild Poochyena L5", "Poochyena", 5, 0.3),
    ]
    print("Known-move retention ranking for Henry (what the set loses without each move), pool = boss + grunt + wild:")
    for name, loss, modelled in mr.rank_known_moves(current, me, [*boss, grunt, *wild], readiness._damage_range):
        print(f"   {name:13s} loses {loss:+.3f} {'' if modelled else '(not modelled: never the first to go)'}")
    show("A. what the bot saw: only the Rusturf grunt", current, "Absorb", me, [grunt])
    show("B. Roxanne's roster only", current, "Absorb", me, boss)
    show("C. boss + grunt + wild tables", current, "Absorb", me, [*boss, grunt, *wild])
    team_without_grass = [
        (fighter("Taillow", 15), moves("Peck", "Growl", "Focus Energy", "Quick Attack")),
        (fighter("Whismur", 15), moves("Pound", "Uproar", "Astonish", "Howl")),
    ]
    show(
        "D. as C, teammates with no Grass move (Absorb is the team's only Grass)",
        current,
        "Absorb",
        me,
        [*boss, grunt, *wild],
        team_without_grass,
    )
    team_with_grass = [
        (fighter("Treecko", 15), moves("Pound", "Leer", "Absorb", "Quick Attack")),
        (fighter("Shroomish", 15), moves("Tackle", "Absorb", "Stun Spore", "Leech Seed")),
    ]
    show("E. as C, teammates already have Grass", current, "Absorb", me, [*boss, grunt, *wild], team_with_grass)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
