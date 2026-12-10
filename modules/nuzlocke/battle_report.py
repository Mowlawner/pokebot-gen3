"""The damage and status report the chronicle attaches to a trainer battle (owner, 2026-11-30).

Who hurt whom: for each of our Pokémon the damage it did to each opposing Pokémon, for each opposing Pokémon the damage it did to each of ours, the
heaviest single hit and the moves used on each side, the damage that no attack explains (poison and burn ticks, recoil, confusion, weather, and so
on) and the status effects that started or ended.

Everything here is *observed*: a hit is a drop in a battler's HP between two sampled frames, attributed to whoever and whatever the ROM named as the
attacker and the current move on that frame. Three consequences the reader should know:

* a hit is clipped by the target's remaining HP (a 30-damage move on a 10-HP foe is recorded as 10);
* damage the ROM does not name an attack for is reported separately, never given to the last attacker (``residual_damage``); a poison or burn tick
  is recognised only when the drop equals the tick the target's status would deal, so it is an inference, and is labelled ``status_tick``;
* a flickering HP read can add a phantom hit. Each target carries its ``max_hp`` and an ``over_hp`` flag (damage above its max HP plus the healing
  seen) so an inflated total is visible instead of silently believed.

Pure and deterministic: the same hits always give the same report, in a stable order.
"""

from __future__ import annotations

from typing import Any, Iterable

# Permanent statuses (the strings ``StatusCondition`` carries) whose end-of-turn damage can be recognised from the size of the drop.
_EIGHTH_TICK = frozenset({"poisoned", "burned"})
_SIXTEENTH_TICK = frozenset({"badly poisoned"})


def status_tick_matches(status: str | None, max_hp: int, drop: int, *, fainted: bool = False) -> bool:
    """Whether a drop of ``drop`` HP is exactly what ``status`` deals at end of turn (a knockout may deal less than the full tick)."""

    if not status or max_hp <= 0 or drop <= 0:
        return False
    if status in _EIGHTH_TICK:
        unit = max(1, max_hp // 8)
        return drop == unit or (fainted and drop < unit)
    if status in _SIXTEENTH_TICK:
        unit = max(1, max_hp // 16)
        # Toxic deals one unit more each turn (up to 15), so any multiple of the unit is a plausible tick.
        return (drop % unit == 0 and drop // unit <= 15) or (fainted and drop < unit * 15)
    return False


def _member_key(species: str | None, party_index: int | None, identity: Any) -> tuple:
    return (identity,) if identity is not None else (species, party_index)


class _Tally:
    """Damage one attacker did, by move and by target."""

    def __init__(self, species: str | None, level: int | None, nickname: str | None, order: int) -> None:
        self.species, self.level, self.nickname, self.order = species, level, nickname, order
        self.total = 0
        self.hits = 0
        self.moves: dict[str, dict[str, int]] = {}
        self.targets: dict[tuple, dict[str, Any]] = {}
        self.heaviest: dict[str, Any] | None = None

    def add(
        self, hit, target_key: tuple, target_species: str | None, target_level: int | None, move: str | None
    ) -> None:
        damage = hit.damage
        self.total += damage
        self.hits += 1
        label = move or "(unnamed)"
        entry = self.moves.setdefault(label, {"hits": 0, "total": 0, "max": 0})
        entry["hits"] += 1
        entry["total"] += damage
        entry["max"] = max(entry["max"], damage)
        target = self.targets.setdefault(
            target_key,
            {
                "species": target_species,
                "level": target_level,
                "damage": 0,
                "hits": 0,
                "max_hp": hit.max_hp,
                "fainted": False,
                "heaviest": None,
            },
        )
        target["damage"] += damage
        target["hits"] += 1
        target["max_hp"] = max(target["max_hp"], hit.max_hp)
        target["fainted"] = target["fainted"] or hit.fainted
        brief = {"move": move, "damage": damage, "critical": bool(hit.critical), "target": target_species}
        if target["heaviest"] is None or damage > target["heaviest"]["damage"]:
            target["heaviest"] = {"move": move, "damage": damage, "critical": bool(hit.critical)}
        if self.heaviest is None or damage > self.heaviest["damage"]:
            self.heaviest = brief


def _render(tallies: Iterable[_Tally], healed: dict[tuple, int]) -> list[dict]:
    rendered = []
    for tally in sorted(tallies, key=lambda item: item.order):
        targets = []
        for key, target in tally.targets.items():
            budget = target["max_hp"] + healed.get(key, 0)
            targets.append(
                {
                    "species": target["species"],
                    "level": target["level"],
                    "damage": target["damage"],
                    "hits": target["hits"],
                    "max_hp": target["max_hp"],
                    "over_hp": target["damage"] > budget,
                    "fainted": target["fainted"],
                    "heaviest": target["heaviest"],
                }
            )
        rendered.append(
            {
                "nickname": tally.nickname,
                "species": tally.species,
                "level": tally.level,
                "total": tally.total,
                "hits": tally.hits,
                "heaviest": tally.heaviest,
                "moves": sorted(
                    ({"move": name, **values} for name, values in tally.moves.items()),
                    key=lambda item: (-item["max"], -item["total"], item["move"]),
                ),
                "targets": targets,
            }
        )
    return rendered


def build_battle_report(
    hits: Iterable,
    status_events: Iterable[dict] = (),
    *,
    own_nicknames: dict | None = None,
    healed: dict | None = None,
) -> dict:
    """The report for one battle.

    ``hits`` are the chronicle's ``Hit`` records. ``own_nicknames`` maps a Pokémon's identity to its nickname so two of one species can be told
    apart; ``healed`` maps ``(side, member key)`` to the HP it was seen to regain (see ``over_hp``).
    """

    own_nicknames = own_nicknames or {}
    healed = healed or {}
    dealt: dict[tuple, _Tally] = {}
    taken: dict[tuple, _Tally] = {}
    residual: dict[str, dict[str, Any]] = {}
    unattributed = {"ours": 0, "theirs": 0}
    moves: dict[str, dict[str, dict[str, int]]] = {"dealt": {}, "taken": {}}
    heaviest = {"dealt": None, "taken": None}
    healed_own = {key[1:]: value for key, value in healed.items() if key and key[0] == "own"}
    healed_opponent = {key[1:]: value for key, value in healed.items() if key and key[0] == "opponent"}

    for hit in hits:
        target_is_opponent = hit.target_side == "opponent"
        side_key = "ours" if target_is_opponent else "theirs"  # whose HP dropped: ours means they lost it
        target_key = _member_key(
            hit.target_species, getattr(hit, "target_party_index", None), getattr(hit, "target_identity", None)
        )
        same_slot = getattr(hit, "attacker_slot", None) is not None and hit.attacker_slot == hit.target_slot
        if same_slot or (hit.attacker_species is not None and getattr(hit, "attacker_side", None) == hit.target_side):
            kind = (
                "status_tick"
                if status_tick_matches(getattr(hit, "target_status", None), hit.max_hp, hit.damage, fainted=hit.fainted)
                else "other_residual"
            )
            owner = "opponent" if target_is_opponent else "own"
            bucket = residual.setdefault(
                f"{owner}:{kind}",
                {"side": "theirs" if target_is_opponent else "ours", "kind": kind, "damage": 0, "events": 0},
            )
            bucket["damage"] += hit.damage
            bucket["events"] += 1
            continue
        if hit.attacker_species is None:
            unattributed["ours" if target_is_opponent else "theirs"] += hit.damage
            continue
        attacker_key = _member_key(
            hit.attacker_species, getattr(hit, "attacker_party_index", None), getattr(hit, "attacker_identity", None)
        )
        book = dealt if target_is_opponent else taken
        tally = book.get(attacker_key)
        if tally is None:
            identity = getattr(hit, "attacker_identity", None)
            nickname = own_nicknames.get(identity) if target_is_opponent else None
            tally = book[attacker_key] = _Tally(hit.attacker_species, hit.attacker_level, nickname, len(book))
        tally.add(hit, target_key, hit.target_species, hit.target_level, hit.move)
        name = "dealt" if target_is_opponent else "taken"
        entry = moves[name].setdefault(hit.move or "(unnamed)", {"hits": 0, "total": 0, "max": 0})
        entry["hits"] += 1
        entry["total"] += hit.damage
        entry["max"] = max(entry["max"], hit.damage)
        if heaviest[name] is None or hit.damage > heaviest[name]["damage"]:
            heaviest[name] = {
                "attacker": hit.attacker_species,
                "nickname": tally.nickname,
                "move": hit.move,
                "damage": hit.damage,
                "critical": bool(hit.critical),
                "target": hit.target_species,
            }

    def top_moves(name: str) -> list[dict]:
        return sorted(
            ({"move": move, **values} for move, values in moves[name].items()),
            key=lambda item: (-item["max"], -item["total"], item["move"]),
        )

    return {
        "damage_dealt": _render(dealt.values(), healed_opponent),
        "damage_taken": _render(taken.values(), healed_own),
        "heaviest_hit": heaviest,
        "moves": {"dealt": top_moves("dealt"), "taken": top_moves("taken")},
        "residual_damage": sorted(residual.values(), key=lambda item: (item["side"], item["kind"])),
        "unattributed_damage": unattributed,
        "status_effects": list(status_events),
    }
