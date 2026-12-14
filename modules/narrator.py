"""Short plain-language lines about what the bot is doing and plans to do.

The default console used to be Rich panels and ``KIND: key=value`` diagnostics. Those are still written, in full, to the event log (``events.jsonl``);
``--verbose-console`` also prints them. Without it the console shows only what this module says: one sentence per meaningful change, built from the
same structured events (so no emitter had to change). ``narrate`` is a pure function of one event; ``Narrator`` adds de-duplication and rate limits.
"""

from __future__ import annotations

import re
import time
from typing import Callable

# Events that mean the bot is struggling are never silent, even without the narrator's other lines.
STUCK_KINDS = frozenset({"CAMPAIGN_NO_PROGRESS", "CAMPAIGN_CONTROLLER_STALLED", "CAMPAIGN_RECOVERY_STALLED"})

_BATTLE_PHRASES = {
    "wild_training": "Training on a wild {opponent}.",
    "wild_capture": "Trying to catch a wild {opponent} ({reason}).",
    "wild_flee": "Running from a wild {opponent} ({reason}).",
    "trainer": "Fighting a trainer's {opponent}.",
    "scripted_defeat": "Scripted fight against {opponent}.",
}
_HEAL_REASONS = {
    "capture_needs_a_healed_member": "the next capture needs a healthy Pokémon",
    "trainer_needs_more_hp": "the next trainer needs more HP",
}
_OBJECTIVE_NAMES = {
    "complete_new_game_setup": "the new-game setup",
    "obtain_starter": "choosing a starter",
    "complete_intro_rival": "the rival's first battle",
    "obtain_oaks_parcel": "fetching Oak's parcel",
    "receive_pokedex": "delivering the parcel and getting the Pokédex",
    "complete_viridian_old_man": "the old man's catching lesson",
    "prepare_brock": "getting ready for Brock",
    "defeat_brock": "beating Brock",
    "prepare_roxanne": "getting ready for Roxanne",
    "defeat_roxanne": "beating Roxanne",
    "prepare_misty": "getting ready for Misty",
    "defeat_misty": "beating Misty",
    "sail_to_dewford": "sailing to Dewford",
    "prepare_brawly": "getting ready for Brawly",
    "defeat_brawly": "beating Brawly",
    "training": "training",
    "transit": "travelling",
    "restock_recovery_items": "restocking healing items",
}


def game_map_label(pair: tuple[int, int]) -> str:
    """The active game's name for a ``(group, number)`` map id (Hoenn and Kanto ids collide, so the game decides)."""

    try:
        from modules.context import context
        from modules.map_data import MapFRLG, MapRSE

        return (MapFRLG if context.rom.is_frlg else MapRSE)(pair).pretty_name
    except Exception:  # noqa: BLE001 - an unknown id or no ROM: say the raw id
        return f"map {pair}"


def _map_name(token: str | None, map_label: Callable[[tuple[int, int]], str]) -> str:
    match = re.search(r"\((\d+),\s*(\d+)\)", token or "")
    if not match:
        return (token or "somewhere").strip()
    return map_label((int(match.group(1)), int(match.group(2))))


def _item_name(constant: str) -> str:
    return constant.removeprefix("ITEM_").replace("_", " ").title()


def objective_phrase(objective: str | None, map_label: Callable[[tuple[int, int]], str]) -> str | None:
    """A person-readable name for an objective id (``None`` when there is no objective)."""

    if not objective or objective == "None":
        return None
    if objective in _OBJECTIVE_NAMES:
        return _OBJECTIVE_NAMES[objective]
    if objective.startswith("obtain_encounter:"):
        parts = objective.split(":")
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            return f"hunting for the first encounter on {map_label((int(parts[1]), int(parts[2])))}"
    if objective.startswith("collect_item:"):
        item = objective.rsplit(":", 1)[-1]
        return f"picking up a free {_item_name(item)}"
    return objective.replace("_", " ")


def narrate(
    kind: str,
    fields: dict[str, str],
    text: str = "",
    *,
    map_label: Callable[[tuple[int, int]], str] = lambda pair: f"map {pair}",
) -> str | None:
    """One plain sentence for an event, or ``None`` when the event is not worth saying."""

    if kind == "CAMPAIGN_OBJECTIVE_COMPLETED":
        phrase = objective_phrase(fields.get("objective"), map_label)
        return f"Finished {phrase}." if phrase else None
    if kind == "CAMPAIGN_HANDOFF":
        phrase = objective_phrase(fields.get("objective"), map_label)
        if phrase is None:
            return None
        if fields.get("phase") == "RECOVERY":
            return "Heading to a Pokémon Center to heal."
        return f"Now: {phrase}."
    if kind == "CAMPAIGN_COMPLETE":
        return "All objectives are done; waiting."
    if kind == "BATTLE_KIND":
        template = _BATTLE_PHRASES.get(fields.get("kind", ""))
        if template is None:
            return None
        return template.format(
            opponent=fields.get("opponent", "Pokémon"), reason=fields.get("reason", "no reason given")
        )
    if kind == "CAMPAIGN_HEALING_NECESSARY":
        reason = _HEAL_REASONS.get(
            fields.get("reasons", ""), (fields.get("reasons") or "the party is hurt").replace("_", " ")
        )
        return f"Going to heal first: {reason}."
    if kind == "CAMPAIGN_TRAINER_HUNT":
        trainer = (fields.get("trainer") or "a trainer").rsplit(":", 1)[-1]
        if fields.get("decision") == "engage":
            return f"Going to fight trainer {trainer}: the planner rates it safe."
        return f"Putting off trainer {trainer} for now: {fields.get('reason', 'not safe yet')}."
    if kind == "CAMPAIGN_LEVEL_SPREAD":
        spread, band = fields.get("spread", "?"), fields.get("band", "?")
        outside = fields.get("outside_band", "[]")
        return f"Team level spread is {spread} (band {band})" + (
            "." if outside in ("[]", "") else f"; ahead of the band: {outside.strip('[]')}."
        )
    if kind == "CAMPAIGN_TRAINING_DECLINED_RECOVERY":
        return "A training fight went badly; healing before training again."
    if kind == "PICKUP_COLLECTED":
        match = re.search(r"\((ITEM_\w+) x(\d+)\)", text)
        if match:
            quantity = int(match.group(2))
            return f"Picked up {quantity} {_item_name(match.group(1))}."
        return "Picked up a free item."
    if kind == "CAMPAIGN_PICKUPS_COLLECT":
        match = re.search(r"collect_item:\w+:\w+:[\d,]+:(ITEM_\w+)", text)
        return f"Plan: grab a free {_item_name(match.group(1))} on the way." if match else None
    if kind == "CAMPAIGN_ENCOUNTER_OUTLOOK":
        area = _map_name(fields.get("map"), map_label)
        target = fields.get("target")
        likely = re.search(r"most_likely='([^']+)'\((\d+%)\)", text)
        if not target:
            return None
        line = f"Hunting on {area}: hoping to catch a {target} ({fields.get('p_target', '?')} per encounter)"
        return line + (f", most likely a {likely.group(1)} ({likely.group(2)})." if likely else ".")
    if kind == "CAMPAIGN_PREPARATION_APPROACH_MAP":
        chosen = _map_name(fields.get("chosen"), map_label)
        planned = _map_name(fields.get("planned"), map_label)
        suffix = "" if chosen == planned else f" (planned {planned}, but this is on the way and scores as well)"
        return f"Training on {chosen}{suffix}."
    if kind == "CAMPAIGN_EXTRA_TRAINER_PASS":
        area = _map_name(fields.get("map"), map_label)
        count = fields.get("undefeated_trainers", "some")
        return f"Fighting the {count} trainer(s) on {area} for experience before grass."
    if kind == "NUZLOCKE_TRAINING_ASSIGNMENT":
        match = re.search(r"assigned slot (\d+): deficit (\d+) to level (\d+)", text)
        if match:
            return f"Training party slot {int(match.group(1)) + 1}: {match.group(2)} levels short of {match.group(3)}."
        if "released" in text:
            return "Not training that Pokémon any more: the situation no longer supports it."
        return None
    if kind in STUCK_KINDS:
        return f"Seems stuck ({(fields.get('reason') or fields.get('native_function') or 'no progress').strip()[:80]}); trying to recover."
    return None


class Narrator:
    """Turns the event stream into console lines, skipping repeats and flapping."""

    def __init__(
        self,
        say: Callable[[str], None],
        *,
        map_label: Callable[[tuple[int, int]], str] = lambda pair: f"map {pair}",
        clock: Callable[[], float] = time.monotonic,
        repeat_seconds: float = 20.0,
    ) -> None:
        self._say = say
        self._map_label = map_label
        self._clock = clock
        self._repeat_seconds = repeat_seconds
        self._last_by_sentence: dict[str, float] = {}
        self._last_handoff: tuple | None = None

    def observe(self, kind: str, fields: dict[str, str], text: str = "") -> str | None:
        """Handle one event; returns the sentence said (``None`` when nothing was said)."""

        if kind == "CAMPAIGN_HANDOFF":
            key = (fields.get("objective"), fields.get("phase"))
            if key == self._last_handoff:
                return None
            self._last_handoff = key
        sentence = narrate(kind, fields, text, map_label=self._map_label)
        if sentence is None:
            return None
        now = self._clock()
        previous = self._last_by_sentence.get(sentence)
        if previous is not None and now - previous < self._repeat_seconds:
            return None
        self._last_by_sentence[sentence] = now
        if len(self._last_by_sentence) > 200:
            self._last_by_sentence = {
                key: stamp for key, stamp in self._last_by_sentence.items() if now - stamp < self._repeat_seconds
            }
        self._say(sentence)
        return sentence
