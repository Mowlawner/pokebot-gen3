"""Chronicle: a durable, story-shaped journal of the campaign (owner, 2026-11-23).

The event store is the factual spine (frames, maps, battles, captures, faints) but it cannot tell a story: it does not say who a trainer was, how a
Pokémon died, what a level-up or a new move was, or which encounter was burned and how. The chronicle records those facts, and only facts. It does not
write prose (the owner does), and it never changes a decision: every hook is wrapped so a failure here cannot reach the run.

Storage follows the event store's save boundary. Entries wait in memory (mirrored to ``chronicle.pending.jsonl`` so a supervised run, which never
saves, is still readable) and are appended to ``chronicle.jsonl`` when the game saves; an emulator reload discards what was not saved. The file
therefore describes the timeline the save describes, and no other.

Each line is one JSON object: ``schema_version``, ``seq``, ``kind``, ``frame``, ``game_seconds``, ``session_id``, ``location`` and ``details``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

SCHEMA_VERSION = 1
FRAMES_PER_SECOND = 60.0

# Trainer classes (``TRAINER_CLASS_*``) whose battles are the campaign's set pieces. The Emerald ROM numbers them.
BOSS_TRAINER_CLASSES: dict[int, str] = {
    0x0D: "Aqua Leader",
    0x1F: "Elite Four",
    0x20: "Gym Leader",
    0x26: "Champion",
    0x32: "Rival",
    0x35: "Magma Leader",
}

# Campaign facts that are bookkeeping, not story.
_BOOKKEEPING_FACT_PREFIXES = ("pokeballs", "recovery", "text_speed", "wall_clock", "new_game")

# Encounter statuses (``rules.py``) that mean the area's one encounter is spent without a capture.
BURNED_STATUSES = frozenset({"fainted", "lost_without_capture"})

# Who left a battle, from the game's own outcome code (``BattleOutcome``): the player ran, was teleported or forfeited, or the opposing Pokémon fled or teleported
# (Abra, a roaming Pokémon, Roar). A wild Pokémon that can flee at all is rare, so this must be read from the outcome, never guessed.
PLAYER_LEFT_OUTCOMES = frozenset({"RanAway", "PlayerTeleported", "Forfeited"})
WILD_LEFT_OUTCOMES = frozenset({"OpponentFled", "OpponentTeleported"})

# A fact, badge or inventory change counts only once it has held this many consecutive observed frames. Live run 53 recorded 3,021 story milestones,
# 30 badges (one of them 12 times, none earned) and 648 item uses from reads that flickered at resets, map changes and menus.
STABLE_FRAMES = 30
# An inventory change that empties this many different items at once is a garbled read, not a use.
GARBLED_INVENTORY_ITEMS = 4
# The money ledger. The wallet is read about every quarter second and a change must hold for two reads; a trainer's prize arrives within about
# fifteen seconds of the battle ending (the closing text boxes come first). Entries of these kinds also carry the balance at that moment.
WALLET_READ_INTERVAL = 15
WALLET_STABLE_READS = 2
PAYOUT_WINDOW_FRAMES = 900
MAX_WALLET = 999_999
MAX_PLAUSIBLE_PAYOUT = 30_000
BALANCE_KINDS = frozenset({"badge_earned", "story_milestone", "trainer_defeated"})

# Temporary (volatile) battle conditions worth a line in a battle report; position and bookkeeping states (in the air, charged up, minimized, ...) are not.
NOTABLE_TEMPORARY_STATUSES = frozenset(
    {
        "Confused",
        "Flinched",
        "Infatuated",
        "LeechSeeded",
        "Wrapped",
        "Bide",
        "Nightmare",
        "Cursed",
        "Torment",
        "PerishSong",
        "Uproar",
        "Rage",
        "Substitute",
        "DestinyBond",
        "Yawning",
        "Recharging",
    }
)


# -- the stakes of a critical hit ---------------------------------------------------------------------------------------

# Our critical hit knocked out the wild Pokémon that was the area's one encounter (it burns the encounter).
STAKES_KILLED_ENCOUNTER = "killed_encounter"
# Our critical hit was the knockout of a boss's last Pokémon: it won the fight.
STAKES_BEAT_BOSS = "beat_boss"
# Our critical hit knocked out one of a boss's Pokémon, but not the last.
STAKES_BOSS_MEMBER_KO = "boss_member_ko"
# A critical hit against us knocked out one of our Pokémon.
STAKES_UNLUCKY_DEATH = "unlucky_death"
# A critical hit against us in a boss fight took at least this fraction of the target's max HP, or left it at or under the low-HP mark.
STAKES_BOSS_CRIT_AGAINST_US = "boss_crit_against_us"
BOSS_CRIT_DAMAGE_FRACTION = 0.40
BOSS_CRIT_LOW_HP_FRACTION = 0.25


@dataclass(frozen=True, slots=True)
class Hit:
    """One observed drop in a battler's HP, with what the ROM said caused it."""

    frame: int
    target_side: str  # "own" or "opponent"
    target_slot: int
    target_species: str
    target_level: int | None
    hp_before: int
    hp_after: int
    max_hp: int
    attacker_species: str | None = None
    attacker_level: int | None = None
    move: str | None = None
    critical: bool = False
    # What the battle report needs to tell Pokémon of one species apart and to recognise damage no attack explains (all optional: a reader
    # that cannot supply them leaves the hit as before).
    target_party_index: int | None = None
    target_identity: Any = None
    target_status: str | None = None
    attacker_slot: int | None = None
    attacker_side: str | None = None
    attacker_party_index: int | None = None
    attacker_identity: Any = None

    @property
    def fainted(self) -> bool:
        return self.hp_after <= 0 < self.hp_before

    @property
    def damage(self) -> int:
        return max(0, self.hp_before - self.hp_after)


@dataclass(frozen=True, slots=True)
class BattleFacts:
    """What the stakes rules need to know about the battle a hit happened in."""

    is_trainer: bool
    is_boss: bool
    encounter_eligible: bool
    outcome: str


def critical_hit_stakes(hit: Hit, battle: BattleFacts, *, final_opponent_knockout: bool) -> tuple[str, ...]:
    """Why a critical hit mattered, as tags; empty when it decided nothing worth telling (such hits are not recorded).

    ``final_opponent_knockout`` is true for the last knockout of an opponent Pokémon in a battle the player won.
    Kept in one place so the owner can change what counts as high stakes.
    """

    if not hit.critical:
        return ()
    tags: list[str] = []
    ours = hit.target_side == "opponent"  # we hit them
    if ours and hit.fainted:
        if not battle.is_trainer and battle.encounter_eligible:
            tags.append(STAKES_KILLED_ENCOUNTER)
        if battle.is_boss:
            tags.append(STAKES_BEAT_BOSS if final_opponent_knockout else STAKES_BOSS_MEMBER_KO)
    if not ours:
        if hit.fainted:
            tags.append(STAKES_UNLUCKY_DEATH)
        elif battle.is_boss and hit.max_hp > 0:
            if (
                hit.damage / hit.max_hp >= BOSS_CRIT_DAMAGE_FRACTION
                or hit.hp_after / hit.max_hp <= BOSS_CRIT_LOW_HP_FRACTION
            ):
                tags.append(STAKES_BOSS_CRIT_AGAINST_US)
    return tuple(tags)


# -- storage -----------------------------------------------------------------------------------------------------------


# How long after a join the recorder watches for the whole previous party disappearing (about ten seconds of game time).
_JOIN_WATCH_FRAMES = 600
# How far before a tutorial battle the entries of the Pokémon it lent are searched for (the game builds it well before the battle is seen; entries are matched by
# nickname and species, so a long window cannot reach anything else).
_TUTORIAL_LOOKBACK_FRAMES = 6000


class ChronicleStore:
    """Append-only JSONL with the event store's save boundary (see the module docstring)."""

    def __init__(self, path: Path | str, pending_path: Path | str | None = None) -> None:
        self.path = Path(path)
        self.pending_path = (
            Path(pending_path) if pending_path is not None else self.path.with_name(self.path.stem + ".pending.jsonl")
        )
        self._pending: list[dict[str, Any]] = []
        self._committed_seq = self._last_committed_seq()
        self._clear_pending_file()

    def _last_committed_seq(self) -> int:
        try:
            last = 0
            with self.path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line:
                        last = max(last, int(json.loads(line).get("seq", 0)))
            return last
        except (OSError, ValueError):
            return 0

    def _clear_pending_file(self) -> None:
        try:
            if self.pending_path.exists():
                self.pending_path.unlink()
        except OSError:
            pass

    @property
    def pending(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._pending)

    def append(self, entry: dict[str, Any]) -> dict[str, Any]:
        entry = dict(entry)
        entry["seq"] = self._committed_seq + len(self._pending) + 1
        self._pending.append(entry)
        try:
            with self.pending_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
        except OSError:
            pass
        return entry

    def retract(self, predicate) -> int:
        """Remove the pending (not yet saved) entries ``predicate`` selects and renumber the rest; returns how many were removed.

        For a recording that turns out to describe something that never happened to the player (Wally's lent Zigzagoon is created over several frames, so
        its first frames look like a join before the rest of the party disappears).
        """

        kept = [entry for entry in self._pending if not predicate(entry)]
        removed = len(self._pending) - len(kept)
        if not removed:
            return 0
        for index, entry in enumerate(kept):
            entry["seq"] = self._committed_seq + index + 1
        self._pending[:] = kept
        try:
            with self.pending_path.open("w", encoding="utf-8") as handle:
                for entry in kept:
                    handle.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
        except OSError:
            pass
        return removed

    def commit(self) -> int:
        """Append the pending entries to the durable file; returns how many."""

        if not self._pending:
            return 0
        try:
            with self.path.open("a", encoding="utf-8") as handle:
                for entry in self._pending:
                    handle.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
        except OSError:
            return 0  # kept pending; the next boundary tries again
        committed = len(self._pending)
        self._committed_seq += committed
        self._pending.clear()
        self._clear_pending_file()
        return committed

    def discard(self) -> int:
        """Forget what was not saved (the emulator went back to an earlier timeline)."""

        dropped = len(self._pending)
        self._pending.clear()
        self._clear_pending_file()
        return dropped

    def read_committed(self) -> list[dict[str, Any]]:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                return [json.loads(line) for line in handle if line.strip()]
        except (OSError, ValueError):
            return []


# -- recording ---------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class _Member:
    nickname: str
    species: str
    level: int
    moves: frozenset
    held_item: str | None


@dataclass(slots=True)
class _Battle:
    started_frame: int
    is_trainer: bool
    is_wild: bool
    is_double: bool
    encounter_eligible: bool
    location: tuple | None
    trainer: dict | None = None
    opponent_species: tuple = ()
    battle_type: tuple = ()  # ``BattleStarted.battle_type`` names, e.g. ``("IsMaster", "WallyTutorial")``
    opponent_level: int | None = None  # the last level read for the opposing Pokémon (what a capture is recorded at)
    hits: list = field(default_factory=list)
    items_used: list = field(default_factory=list)
    knockouts: dict = field(default_factory=dict)  # side -> count
    status_events: list = field(default_factory=list)  # permanent and temporary status changes seen on the field
    healed: dict = field(default_factory=dict)  # (side, member key...) -> HP seen regained
    experience_start: dict = field(default_factory=dict)  # party identity -> total experience when the battle began


class ChronicleRecorder:
    """Turns one frame of the runtime's observations into chronicle entries.

    Everything it needs arrives as arguments (``observe``), so the whole recorder is testable without an emulator. The optional ``trainer_lookup``
    returns the active trainer's facts at the start of a trainer battle, and ``battle_probe`` the ROM's view of the last attack
    (``{"critical": bool, "attacker": int, "target": int, "move": str | None, "levels": {slot: level}}``).
    """

    def __init__(
        self,
        store: ChronicleStore,
        *,
        trainer_lookup: Callable[[], dict | None] | None = None,
        battle_probe: Callable[[], dict | None] | None = None,
        wallet_probe: Callable[[], int | None] | None = None,
    ) -> None:
        self.store = store
        self._trainer_lookup = trainer_lookup
        self._battle_probe = battle_probe
        self._wallet_probe = wallet_probe
        self._session_id: str | None = None
        self.reset_baseline()

    # -- lifecycle ------------------------------------------------------------------------------------------------------

    def reset_baseline(self) -> None:
        """Forget what was last seen: the next frame is a fresh baseline and produces no entries."""

        self._party: dict | None = None
        self._badges: set | None = None
        self._facts: set | None = None
        self._encounters: dict | None = None
        self._inventory: dict | None = None
        self._last_frame: int | None = None
        self._battle: _Battle | None = None
        self._previous_hp: dict = {}
        self._previous_status: dict = {}
        self._previous_temporary: dict = {}
        self._recent_captures: dict = {}
        # Captures waiting for their destination (party or a box) to be seen, and the box slots seen entering storage (a boxed capture can be
        # stored before its capture event arrives).
        self._pending_captures: dict = {}
        self._storage_entries: dict = {}
        # The party the player had when a script replaced it wholesale (Wally's catching tutorial lends a Zigzagoon and returns the party after).
        self._swapped_out: dict | None = None
        # Right after joins were recorded: (frame, the party before them, the joined identities, their nicknames). If every member of that party then
        # disappears while the joined ones remain, the "joins" were a script replacing the party (see ``_retract_swap``).
        self._join_watch: tuple | None = None
        self._tutorial_seen = False
        self._tutorial_started_frame: int | None = None
        self._was_in_tutorial = False
        self._last_battle_summary: dict | None = None
        # Debounce state: what already produced an entry, and what is newly true but not yet held long enough.
        self._emitted_badges: set = set()
        self._emitted_facts: set = set()
        self._pending_badges: dict = {}
        self._pending_facts: dict = {}
        self._inventory_candidate: tuple | None = None
        # The money ledger: the last held balance, a changed balance waiting to hold, and when a trainer was last beaten (its prize arrives about then).
        self._wallet: int | None = None
        self._wallet_candidate: tuple | None = None
        self._wallet_read_frame: int | None = None
        self._last_trainer_win_frame: int | None = None

    def discard(self) -> None:
        self.store.discard()
        self.reset_baseline()

    def commit(self, boundary: str = "save") -> int:
        return self.store.commit()

    # -- entry helpers --------------------------------------------------------------------------------------------------

    def _entry(self, kind: str, snapshot, details: dict, *, frame: int | None = None) -> None:
        frame = snapshot.frame if frame is None else frame
        player = getattr(snapshot, "player", None)
        location = {
            "map_group": getattr(player, "map_group", None),
            "map_number": getattr(player, "map_number", None),
            "map_name": getattr(player, "map_name", None),
            "coordinates": list(getattr(player, "coordinates", None) or ()) or None,
        }
        if kind in BALANCE_KINDS and self._wallet is not None:
            details = {**details, "balance": self._wallet}
        self.store.append(
            {
                "schema_version": SCHEMA_VERSION,
                "kind": kind,
                "frame": frame,
                "game_seconds": round(frame / FRAMES_PER_SECOND, 2),
                "session_id": self._session_id,
                "location": location,
                "details": details,
            }
        )

    # -- the frame ------------------------------------------------------------------------------------------------------

    def observe(
        self, snapshot, events: Iterable = (), rules_state=None, campaign_facts=None, session_id: str | None = None
    ) -> None:
        """Record what changed this frame. Never raises: a failure here must not touch the run."""

        try:
            self._observe(snapshot, tuple(events), rules_state, campaign_facts, session_id)
        except Exception:  # the chronicle is a recording layer; it must never reach the run
            self._failures = getattr(self, "_failures", 0) + 1

    def _observe(self, snapshot, events: tuple, rules_state, campaign_facts, session_id) -> None:
        if session_id is not None:
            self._session_id = session_id
        if self._last_frame is not None and snapshot.frame < self._last_frame:
            self.reset_baseline()
        self._last_frame = snapshot.frame

        # A battle's start opens its context; the HP drops of this frame are sampled next, so a faint or a battle's end arriving in the same frame
        # already finds the hit that caused it; everything else (captures, faints, ends) is processed after.
        for event in events:
            if type(event).__name__ == "BattleStarted":
                self._on_event(snapshot, event, rules_state)
        self._sample_battle(snapshot)
        for event in events:
            if type(event).__name__ != "BattleStarted":
                self._on_event(snapshot, event, rules_state)
        self._record_battle_plans(snapshot)
        self._watch_tutorial_battle(snapshot)
        self._diff_party(snapshot)
        self._flush_captures(snapshot)
        self._diff_inventory(snapshot)
        self._diff_money(snapshot)
        self._diff_badges(snapshot)
        self._diff_facts(snapshot, campaign_facts)
        self._diff_encounters(snapshot, rules_state)

    # -- events ---------------------------------------------------------------------------------------------------------

    def _on_event(self, snapshot, event, rules_state) -> None:
        name = type(event).__name__
        if name == "NuzlockeStarted":
            self._entry("run_started", snapshot, {"party": self._party_brief(snapshot)}, frame=event.frame)
        elif name == "PokemonCaptured":
            self._on_capture(snapshot, event)
        elif name == "StorageChanged":
            for placed in getattr(event, "entered", ()) or ():
                self._storage_entries[placed.identity] = (placed.box, placed.slot, event.frame)
        elif name == "BattleStarted":
            trainer = None
            if event.is_trainer and self._trainer_lookup is not None:
                try:
                    trainer = self._trainer_lookup()
                except Exception:
                    trainer = None
            self._battle = _Battle(
                started_frame=event.frame,
                is_trainer=bool(event.is_trainer),
                is_wild=bool(event.is_wild),
                is_double=bool(event.is_double),
                encounter_eligible=bool(event.encounter_eligible),
                location=event.location,
                trainer=trainer,
                opponent_species=tuple(event.opponent_species),
                battle_type=tuple(str(name) for name in getattr(event, "battle_type", ()) or ()),
                experience_start=self._party_experience(snapshot),
            )
            self._previous_hp = {}
            self._previous_status = {}
            self._previous_temporary = {}
            self._forget_battle_plan()
        elif name == "BattleEnded":
            self._on_battle_ended(snapshot, event)
        elif name == "PokemonFainted":
            self._on_faint(snapshot, event)
        elif name == "WhiteoutOccurred":
            self._entry("whiteout", snapshot, {"run_ending": event.run_ending}, frame=event.frame)
        elif name == "RunFailed":
            self._entry("run_failed", snapshot, {"reason": event.reason}, frame=event.frame)

    def _record_battle_plans(self, snapshot) -> None:
        """Write the plan entries the planner published since the last frame: the intent when the fight's plan forms, and each time it changes."""

        try:
            from modules import battle_plan_log

            for entry in battle_plan_log.take_pending():
                kind = entry.pop("kind")
                frame = entry.pop("frame", None)
                self._entry(kind, snapshot, entry, frame=frame)
        except Exception:  # the chronicle is a recording layer; it must never reach the run
            pass

    def _forget_battle_plan(self) -> None:
        try:
            from modules import battle_plan_log

            battle_plan_log.clear()
        except Exception:
            pass

    def _finish_battle_plan(self) -> dict | None:
        try:
            from modules import battle_plan_log

            record = battle_plan_log.finish()
        except Exception:
            record = None
        try:
            from modules.nuzlocke import boss_fight_log

            from modules.context import context

            outcome = boss_fight_log.finish(getattr(context, "campaign_boss_plan", None))
            if outcome:
                from modules.console import print_always

                for item in outcome:
                    print_always(lambda item=item: f"CAMPAIGN_BOSS_PLAN_OUTCOME: {boss_fight_log.describe(item)}")
                record = {**(record or {}), "boss_plan_outcome": outcome}
        except Exception:  # the chronicle is a recording layer; it must never reach the run
            pass
        return record

    def _is_boss(self, trainer: dict | None) -> bool:
        if not trainer:
            return False
        if "is_boss" in trainer:
            return bool(trainer["is_boss"])  # the live lookup decided it from this game's own class names
        return (
            trainer.get("class_id") in BOSS_TRAINER_CLASSES
        )  # a bare record: Emerald's numbering is all there is to go on

    @staticmethod
    def _class_label(trainer: dict | None) -> str | None:
        trainer = trainer or {}
        if "class_name" in trainer:
            return trainer[
                "class_name"
            ]  # None is an answer: the live lookup could not name the class, and Emerald's table must not label it
        return BOSS_TRAINER_CLASSES.get(trainer.get("class_id"))

    @staticmethod
    def _take_flee_note() -> dict | None:
        try:
            from modules import battle_plan_log

            return battle_plan_log.take_flee()
        except Exception:
            return None

    @staticmethod
    def _party_experience(snapshot) -> dict:
        """Total experience by party identity (members whose experience cannot be read are left out: unknown is not zero)."""

        result = {}
        for member in getattr(snapshot, "party", ()):
            experience = getattr(member, "experience", None)
            if member.egg or member.identity is None or experience is None:
                continue
            result[member.identity] = (member.nickname, int(experience))
        return result

    def _battle_experience(self, snapshot, battle) -> dict | None:
        """Experience each party member gained during ``battle`` (``None`` when it could not be measured).

        ``total`` is the party's gain, ``by_member`` names who got it (members that gained nothing are omitted), so experience rates can be read
        straight from the chronicle instead of being inferred from level-ups.
        """

        before = battle.experience_start
        after = self._party_experience(snapshot)
        if not before or not after:
            return None
        gained = {
            after[identity][0]: after[identity][1] - before[identity][1]
            for identity in before
            if identity in after and after[identity][1] > before[identity][1]
        }
        return {"total": sum(gained.values()), "by_member": gained}

    def _on_battle_ended(self, snapshot, event) -> None:
        battle = self._battle
        self._battle = None
        self._previous_hp = {}
        self._previous_status = {}
        self._previous_temporary = {}
        if battle is None:
            return
        outcome = str(event.outcome)
        trainer = battle.trainer
        experience = self._battle_experience(snapshot, battle)
        is_boss = self._is_boss(trainer)
        facts = BattleFacts(battle.is_trainer, is_boss, battle.encounter_eligible, outcome)
        opponent_knockouts = [hit for hit in battle.hits if hit.target_side == "opponent" and hit.fainted]
        roster_size = len((trainer or {}).get("roster") or ())
        final_ko = opponent_knockouts[-1] if opponent_knockouts and outcome.casefold() == "won" else None
        for hit in battle.hits:
            tags = critical_hit_stakes(hit, facts, final_opponent_knockout=hit is final_ko)
            if tags:
                self._entry("critical_hit", snapshot, self._hit_details(hit, tags, battle, trainer), frame=hit.frame)
        report = self._battle_report(snapshot, battle) if event.is_trainer else None
        # What the bot meant to do, next to how it went (``our_losses`` below is the outcome to compare with ``expected_faints``).
        plan = self._finish_battle_plan() if event.is_trainer else None
        if event.is_trainer and outcome.casefold() == "won":
            self._last_trainer_win_frame = snapshot.frame
            self._entry(
                "trainer_defeated",
                snapshot,
                {
                    "trainer": (trainer or {}).get("name"),
                    "trainer_class": self._class_label(trainer),
                    "boss": is_boss,
                    "roster": (trainer or {}).get("roster"),
                    "double_battle": battle.is_double,
                    # A trainer cannot lose more Pokémon than it has: a flickering HP read can repeat a knockout (Tommy's two Geodudes read as four).
                    "our_knockouts": (
                        min(len(opponent_knockouts), roster_size) if roster_size else len(opponent_knockouts)
                    ),
                    "our_losses": sum(1 for hit in battle.hits if hit.target_side == "own" and hit.fainted),
                    "items_used": list(battle.items_used),
                    "experience": experience,
                    "battle_report": report,
                    "battle_plan": plan,
                },
                frame=event.frame,
            )
        elif event.is_trainer:
            self._entry(
                "trainer_battle_ended",
                snapshot,
                {
                    "trainer": (trainer or {}).get("name"),
                    "outcome": outcome,
                    "boss": is_boss,
                    "experience": experience,
                    "battle_report": report,
                    "battle_plan": plan,
                },
                frame=event.frame,
            )
        fled_by = "player" if outcome in PLAYER_LEFT_OUTCOMES else "wild" if outcome in WILD_LEFT_OUTCOMES else None
        flee = self._take_flee_note() if fled_by == "player" else None
        if fled_by is not None and not event.is_trainer:
            self._entry(
                "battle_fled",
                snapshot,
                {
                    "fled_by": fled_by,
                    "outcome": outcome,
                    "opponent_species": list(battle.opponent_species),
                    "opponent_level": battle.opponent_level,
                    "reason": (flee or {}).get("reason") if fled_by == "player" else None,
                    "detail": (flee or {}).get("rationale") if fled_by == "player" else None,
                    "experience": experience,
                    "balls_thrown": sum(
                        int(entry.get("quantity", 0) or 0)
                        for entry in battle.items_used
                        if str(entry.get("item", "")).endswith("Ball")
                    ),
                },
                frame=event.frame,
            )
        if not event.is_trainer and fled_by is None:
            # A wild battle that was fought to an end (won, caught, or lost): its own record, so experience per battle is measurable.
            self._entry(
                "wild_battle_ended",
                snapshot,
                {
                    "outcome": outcome,
                    "opponent_species": list(battle.opponent_species),
                    "opponent_level": battle.opponent_level,
                    "experience": experience,
                },
                frame=event.frame,
            )
        self._last_battle_summary = {
            "frame": event.frame,
            "outcome": outcome,
            "fled_by": fled_by,
            "flee_reason": (flee or {}).get("reason"),
            "is_trainer": bool(event.is_trainer),
            "trainer": (trainer or {}).get("name"),
            "opponent_species": list(battle.opponent_species),
            "items_used": list(battle.items_used),
            "last_hit": self._hit_brief(battle.hits[-1]) if battle.hits else None,
        }

    def _battle_report(self, snapshot, battle: _Battle) -> dict | None:
        """Who hurt whom in this battle (see ``battle_report``); ``None`` when building it failed, so the entry it belongs to is still written."""

        try:
            from .battle_report import build_battle_report

            nicknames = {
                member.identity: member.nickname
                for member in getattr(snapshot, "party", ())
                if getattr(member, "identity", None) is not None
            }
            return build_battle_report(battle.hits, battle.status_events, own_nicknames=nicknames, healed=battle.healed)
        except Exception:
            return None

    @staticmethod
    def _hit_brief(hit: Hit) -> dict:
        return {
            "target": hit.target_species,
            "target_side": hit.target_side,
            "attacker": hit.attacker_species,
            "attacker_level": hit.attacker_level,
            "move": hit.move,
            "critical": hit.critical,
            "damage": hit.damage,
            "fainted": hit.fainted,
        }

    def _hit_details(self, hit: Hit, tags, battle: _Battle, trainer: dict | None) -> dict:
        return {
            "stakes": list(tags),
            "by": "us" if hit.target_side == "opponent" else "them",
            "attacker": hit.attacker_species,
            "attacker_level": hit.attacker_level,
            "move": hit.move,
            "target": hit.target_species,
            "target_level": hit.target_level,
            "hp_before": hit.hp_before,
            "hp_after": hit.hp_after,
            "max_hp": hit.max_hp,
            "fainted": hit.fainted,
            "trainer": (trainer or {}).get("name"),
            "trainer_class": self._class_label(trainer),
            "wild": battle.is_wild,
            "encounter_eligible": battle.encounter_eligible,
        }

    def _on_faint(self, snapshot, event) -> None:
        battle = self._battle
        # A faint can arrive in the same frame as the battle's end and after it was processed: the battle just closed is still the one it happened in.
        just_ended = self._last_battle_summary if battle is None and self._last_battle_summary else None
        if just_ended is not None and not (0 <= snapshot.frame - just_ended["frame"] <= 120):
            just_ended = None
        killer = None
        if battle is not None:
            for hit in reversed(battle.hits):
                if hit.target_side == "own" and hit.target_species == event.species and hit.fainted:
                    killer = hit
                    break
        details = {
            "nickname": event.nickname,
            "species": event.species,
            "level": self._level_of(snapshot, event.identity, event.species),
            "cause": event.cause,
            "killed_by": killer.attacker_species if killer else None,
            "killer_level": killer.attacker_level if killer else None,
            "move": killer.move if killer else None,
            "critical": bool(killer.critical) if killer else None,
            "trainer": ((battle.trainer or {}).get("name") if battle else (just_ended or {}).get("trainer")),
            "wild": battle.is_wild if battle else (not just_ended["is_trainer"] if just_ended else None),
        }
        self._entry("pokemon_fainted", snapshot, details, frame=event.frame)

    @staticmethod
    def _level_of(snapshot, identity, species) -> int | None:
        for member in getattr(snapshot, "party", ()):
            if (identity is not None and member.identity == identity) or (
                identity is None and member.species == species
            ):
                return member.level
        return None

    # -- battle sampling ------------------------------------------------------------------------------------------------

    def _sample_battle(self, snapshot) -> None:
        """Per frame in battle: note each drop in a battler's HP and what the ROM says caused it, and each status that starts or ends."""

        battle = self._battle
        view = getattr(snapshot, "battle", None)
        if battle is None or view is None or not getattr(view, "ready", True):
            return
        probe = None
        if self._battle_probe is not None:
            try:
                probe = self._battle_probe()
            except Exception:
                probe = None
        levels = (probe or {}).get("levels") or {}
        temporary = (probe or {}).get("temporary") or {}
        slots = []
        for position, mon in enumerate(getattr(view, "own_active", ())):
            slots.append((position * 2, "own", mon))
        for position, mon in enumerate(getattr(view, "opponent_active", ())):
            slots.append((position * 2 + 1, "opponent", mon))
        by_slot = {slot: (side, mon) for slot, side, mon in slots}
        for slot, side, mon in slots:
            key = (slot, mon.species)
            self._sample_status(battle, probe, by_slot, slot, side, mon, key, temporary.get(slot), snapshot.frame)
            if side == "opponent":
                level = levels.get(slot) or getattr(mon, "level", None)
                if level:
                    battle.opponent_level = int(level)
            now = int(mon.current_hp)
            before = self._previous_hp.get(key)
            self._previous_hp[key] = now
            if before is not None and now > before:
                member = self._member_key(mon)
                battle.healed[(side, *member)] = battle.healed.get((side, *member), 0) + (now - before)
            if before is None or now >= before:
                continue
            attacker_slot = (probe or {}).get("attacker")
            attacker_side, attacker = by_slot.get(attacker_slot, (None, None))
            critical = bool(probe and probe.get("critical") and probe.get("target") == slot)
            hit = Hit(
                frame=snapshot.frame,
                target_side=side,
                target_slot=slot,
                target_species=mon.species,
                target_level=levels.get(slot),
                hp_before=before,
                hp_after=now,
                max_hp=int(mon.max_hp),
                attacker_species=attacker.species if attacker else None,
                attacker_level=levels.get(attacker_slot) if attacker else None,
                move=(probe or {}).get("move") if probe and probe.get("target") == slot else None,
                critical=critical,
                target_party_index=getattr(mon, "party_index", None),
                target_identity=getattr(mon, "identity", None),
                target_status=getattr(mon, "status", None),
                attacker_slot=attacker_slot if attacker else None,
                attacker_side=attacker_side,
                attacker_party_index=getattr(attacker, "party_index", None) if attacker else None,
                attacker_identity=getattr(attacker, "identity", None) if attacker else None,
            )
            battle.hits.append(hit)

    @staticmethod
    def _member_key(mon) -> tuple:
        identity = getattr(mon, "identity", None)
        return (identity,) if identity is not None else (mon.species, getattr(mon, "party_index", None))

    def _sample_status(self, battle, probe, by_slot, slot, side, mon, key, temporary_now, frame) -> None:
        """Record a permanent status that appears or clears, and notable temporary ones (confusion, infatuation, ...), with the ROM's last attacker.

        The first sighting of a battler is its baseline: a status it brought into the fight is not one this fight caused.
        """

        def cause() -> dict | None:
            if not probe:
                return None
            attacker_slot = probe.get("attacker")
            attacker_side, attacker = by_slot.get(attacker_slot, (None, None))
            if attacker is None or attacker_side == side:
                return None  # the ROM names the battler itself (or nobody) as the source: no attacker to blame
            return {"attacker": attacker.species, "move": probe.get("move")}

        status = getattr(mon, "status", None)
        if status is not None:
            previous = self._previous_status.get(key, status)
            self._previous_status[key] = status
            if status != previous:
                event = {
                    "frame": frame,
                    "side": "theirs" if side == "opponent" else "ours",
                    "species": mon.species,
                    "status": status if status != "none" else previous,
                }
                if previous == "none":
                    battle.status_events.append({**event, "change": "inflicted", "by": cause()})
                elif status == "none":
                    battle.status_events.append({**event, "change": "ended", "by": None})
                else:
                    battle.status_events.append({**event, "change": "changed_to", "status": status, "by": cause()})
        if temporary_now is not None:
            notable = frozenset(name for name in temporary_now if name in NOTABLE_TEMPORARY_STATUSES)
            # Baseline only the first time the battler is seen at all; a battler already tracked starts from "nothing" if this is the first
            # frame that carried temporary statuses for it.
            previous = self._previous_temporary.get(key, frozenset() if key in self._previous_hp else notable)
            self._previous_temporary[key] = notable
            for name in sorted(notable - previous):
                battle.status_events.append(
                    {
                        "frame": frame,
                        "side": "theirs" if side == "opponent" else "ours",
                        "species": mon.species,
                        "status": name,
                        "change": "started",
                        "by": cause(),
                    }
                )
            for name in sorted(previous - notable):
                battle.status_events.append(
                    {
                        "frame": frame,
                        "side": "theirs" if side == "opponent" else "ours",
                        "species": mon.species,
                        "status": name,
                        "change": "ended",
                        "by": None,
                    }
                )

    # -- party, inventory, badges, facts, encounters -------------------------------------------------------------------

    @staticmethod
    def _party_brief(snapshot) -> list[dict]:
        return [
            {"nickname": m.nickname, "species": m.species, "level": m.level, "moves": [mv.name for mv in m.moves]}
            for m in getattr(snapshot, "party", ())
            if not m.egg
        ]

    def _on_capture(self, snapshot, event) -> None:
        """A capture is a story fact whether the Pokémon joins the party or goes to a box; a tutorial catch is not one (Wally's in Petalburg; FireRed and LeafGreen's old man in Viridian City is the same battle flag, ``BATTLE_TYPE_OLD_MAN_TUTORIAL``)."""

        battle = self._battle
        if battle is not None and any("tutorial" in name.casefold() for name in battle.battle_type):
            return
        self._recent_captures[event.identity] = event.frame
        balls = [
            entry for entry in (battle.items_used if battle else ()) if str(entry.get("item", "")).endswith("Ball")
        ]
        self._pending_captures[event.identity] = {
            "species": event.species,
            "area": list(event.location) if getattr(event, "location", None) else None,
            "level": battle.opponent_level if battle else None,
            "balls_thrown": sum(int(entry.get("quantity", 0) or 0) for entry in balls) if battle else None,
            "ball": balls[-1]["item"] if balls else None,
            "evolution_branch": getattr(event, "evolution_branch", None),
            "_frame": event.frame,
        }

    def _flush_captures(self, snapshot) -> None:
        """Write each pending capture once its destination (the party, or a box slot) is known, or after a minute without learning it."""

        if not self._pending_captures:
            return
        members = {
            member.identity: member
            for member in getattr(snapshot, "party", ())
            if not member.egg and member.identity is not None
        }
        for identity in list(self._pending_captures):
            details = dict(self._pending_captures[identity])
            frame = details.pop("_frame")
            member = members.get(identity)
            if member is not None:
                destination = {
                    "destination": "party",
                    "nickname": member.nickname,
                    "level": details["level"] or int(member.level),
                }
            elif identity in self._storage_entries:
                box, slot, _stored = self._storage_entries[identity]
                destination = {"destination": "box", "box": box, "slot": slot}
            elif snapshot.frame - frame > 3600:
                destination = {"destination": "unknown"}
            else:
                continue
            del self._pending_captures[identity]
            details.update(destination)
            self._entry("pokemon_captured", snapshot, details, frame=frame)

    def _watch_tutorial_battle(self, snapshot) -> None:
        """Read a tutorial battle from the snapshot itself, not only from the ``BattleStarted`` event: that event waits for a complete opponent identity
        and the scripted Wally battle's opponent may never supply one (Ruby run 50)."""

        battle = getattr(snapshot, "battle", None)
        names = tuple(str(name) for name in (getattr(battle, "battle_type", ()) or ())) if battle is not None else ()
        in_tutorial = any("tutorial" in name.casefold() for name in names)
        self._tutorial_seen = in_tutorial or (self._tutorial_seen and battle is not None)
        if in_tutorial and self._tutorial_started_frame is None:
            self._tutorial_started_frame = snapshot.frame

    def _tutorial_battle_active(self) -> bool:
        return self._tutorial_seen or (
            self._battle is not None and any("tutorial" in name.casefold() for name in self._battle.battle_type)
        )

    def _take_back_the_lent_pokemon(self, current: dict) -> dict:
        """After a tutorial battle: the party the player had is back and the Pokémon the game lent for it is gone. Everything recorded for the lent one
        (its join, level and moves, written while the game was still building it) is retracted, and it leaves the baseline without an entry.

        The lent Pokémon is whichever member of the baseline is missing now; its entries are found by nickname and species, so nothing else is touched
        (Wally's Zigzagoon was logged as a join in runs 47 to 51).
        """

        previous = self._party or {}
        gone = {identity: member for identity, member in previous.items() if identity not in current}
        started = self._tutorial_started_frame
        self._tutorial_started_frame = None
        if not gone:
            return previous
        names = frozenset((member.nickname, member.species) for member in gone.values())
        floor = (started if started is not None else 0) - _TUTORIAL_LOOKBACK_FRAMES
        self.store.retract(
            lambda entry: entry.get("frame", 0) >= floor
            and entry.get("kind") in ("pokemon_joined", "level_up", "moves_changed", "evolution")
            and (entry["details"].get("nickname"), entry["details"].get("species")) in names
        )
        return {identity: member for identity, member in previous.items() if identity in current}

    def _diff_party(self, snapshot) -> None:
        if not getattr(snapshot, "party_available", True):
            return
        if self._tutorial_battle_active():
            # Wally's tutorial battle swaps the party itself (``CB2_InitBattleInternal`` saves it and creates a Lv7 Zigzagoon): nothing the party does while
            # it runs belongs to the player.
            self._was_in_tutorial = True
            return
        current: dict = {}
        for member in getattr(snapshot, "party", ()):
            if member.egg or member.identity is None:
                continue
            current[member.identity] = _Member(
                member.nickname,
                member.species,
                int(member.level),
                frozenset(move.name for move in member.moves),
                member.held_item,
            )
        if self._was_in_tutorial and current:
            self._was_in_tutorial = False
            self._party = self._take_back_the_lent_pokemon(current)
        if not current:
            if self._party is None:
                self._party = {}  # a new game starts with no party: the starter that arrives next is a join
            # A snapshot with no party is a script clearing it before it adds the lent Pokémon (Wally's tutorial), not a party the player has: keeping it as the
            # baseline would log the lent Pokémon, and later the player's own coming back, as joins (run 44).
            return
        previous = self._party
        if self._join_watch is not None and previous is not None:
            started, before_joins, joined, names = self._join_watch
            if snapshot.frame - started > _JOIN_WATCH_FRAMES:
                self._join_watch = None
            elif not (set(current) & set(before_joins)) and (set(current) & joined):
                # Every member the player had is gone and the "joined" ones remain: a script replaced the party over several frames (Wally's lent Zigzagoon is
                # created before the rest of the party is cleared, so its first frames looked like a join). Take back what was recorded for it.
                self.store.retract(
                    lambda entry: entry.get("frame", 0) >= started
                    and entry.get("kind") in ("pokemon_joined", "level_up", "moves_changed", "evolution")
                    and (entry["details"].get("nickname"), entry["details"].get("species")) in names
                )
                self._swapped_out = before_joins
                self._party = before_joins
                self._join_watch = None
                return
        if previous is not None and current:
            if self._swapped_out is not None:
                if set(current) & set(self._swapped_out):
                    previous = (
                        self._swapped_out
                    )  # the party is back: compare with what it was, so the return is not a "join"
                    self._swapped_out = None
                else:
                    return  # still the lent party; ``self._party`` stays the player's real one
            elif previous and not (set(current) & set(previous)):
                # A script replaced the whole party at once (Wally's catching tutorial lends a Zigzagoon and hands the party back). A real party never changes
                # to entirely different Pokémon in one step, so nothing here is a join: not the lent Pokémon, and not the player's own coming back.
                self._swapped_out = previous
                return
        self._party = current
        if previous is None:
            return
        battle_context = self._after_battle_context(snapshot)
        newcomers = [identity for identity in current if identity not in previous]
        if newcomers and previous:
            self._join_watch = (
                snapshot.frame,
                dict(previous),
                frozenset(newcomers),
                frozenset((current[identity].nickname, current[identity].species) for identity in newcomers),
            )
        for identity, member in current.items():
            before = previous.get(identity)
            if before is None:
                captured = identity in self._recent_captures
                source = next((m for m in snapshot.party if m.identity == identity), None)
                self._entry(
                    "pokemon_joined",
                    snapshot,
                    {
                        "how": "captured" if captured else "joined_party",
                        "nickname": member.nickname,
                        "species": member.species,
                        "level": member.level,
                        "met_location": getattr(source, "met_location", None),
                        "moves": sorted(member.moves),
                        "held_item": member.held_item,
                    },
                )
                continue
            if member.species != before.species:
                self._entry(
                    "evolution",
                    snapshot,
                    {
                        "nickname": member.nickname,
                        "from_species": before.species,
                        "to_species": member.species,
                        "level": member.level,
                    },
                )
            if member.level > before.level:
                self._entry(
                    "level_up",
                    snapshot,
                    {
                        "nickname": member.nickname,
                        "species": member.species,
                        "from_level": before.level,
                        "to_level": member.level,
                        **battle_context,
                    },
                )
            learned = sorted(member.moves - before.moves)
            forgotten = sorted(before.moves - member.moves)
            if learned or forgotten:
                self._entry(
                    "moves_changed",
                    snapshot,
                    {
                        "nickname": member.nickname,
                        "species": member.species,
                        "learned": learned,
                        "forgotten": forgotten,
                        **battle_context,
                    },
                )

    def _after_battle_context(self, snapshot) -> dict:
        # Experience is awarded while the battle is still on screen, so the party often changes before the battle-ended event is recorded.
        # That level-up belongs to the battle in progress, not to the previous one (which was either too old to attach or the wrong one).
        battle = self._battle
        if battle is not None:
            return {
                "after_battle": {
                    "trainer": (battle.trainer or {}).get("name"),
                    "opponent_species": list(battle.opponent_species),
                    "outcome": "in_progress",
                }
            }
        summary = self._last_battle_summary
        if summary and 0 <= snapshot.frame - summary["frame"] <= 60 * 30:
            return {
                "after_battle": {
                    "trainer": summary["trainer"],
                    "opponent_species": summary["opponent_species"],
                    "outcome": summary["outcome"],
                }
            }
        return {}

    @staticmethod
    def _campaign_active(snapshot) -> bool:
        """Whether the save-backed campaign observation is real (not a title-screen placeholder with every flag set)."""

        observation = getattr(snapshot, "campaign_observation", None)
        if observation is None:
            return True  # a lightweight snapshot without the field: nothing to gate on
        lifecycle = getattr(getattr(observation, "lifecycle", None), "value", getattr(observation, "lifecycle", None))
        return bool(getattr(observation, "available", False)) and lifecycle == "active"

    @staticmethod
    def _held(current: set, emitted: set, pending: dict) -> list:
        """Names newly present in ``current`` that have now held ``STABLE_FRAMES`` frames (each is returned once, ever)."""

        for name in [name for name in pending if name not in current]:
            pending.pop(name)  # flickered away before it held
        ready = []
        for name in sorted(current - emitted):
            pending[name] = pending.get(name, 0) + 1
            if pending[name] >= STABLE_FRAMES:
                ready.append(name)
                emitted.add(name)
                pending.pop(name)
        return ready

    def _diff_badges(self, snapshot) -> None:
        progression = getattr(snapshot, "progression", None)
        if progression is None or not self._campaign_active(snapshot):
            return
        current = {flag.name for flag in progression.badges if flag.value}
        if self._badges is None:
            self._badges = current
            self._emitted_badges |= current  # already earned when recording began
            return
        self._badges = current
        for name in self._held(current, self._emitted_badges, self._pending_badges):
            self._entry("badge_earned", snapshot, {"badge": name, "total": len(self._emitted_badges)})

    def _diff_facts(self, snapshot, campaign_facts) -> None:
        if campaign_facts is None or not self._campaign_active(snapshot):
            return
        try:
            names = {
                name
                for name in campaign_facts.__dataclass_fields__
                if getattr(campaign_facts, name).value is True and not name.startswith(_BOOKKEEPING_FACT_PREFIXES)
            }
        except (AttributeError, TypeError):
            return
        if self._facts is None:
            self._facts = names
            self._emitted_facts |= names
            return
        self._facts = names
        for name in self._held(names, self._emitted_facts, self._pending_facts):
            self._entry("story_milestone", snapshot, {"fact": name})

    def _diff_money(self, snapshot) -> None:
        """Record every held change of the wallet as ``money_changed`` (balance, delta and a cause), so runs can be compared.

        The cause is read from context, not inferred from the amount: a gain during or just after a trainer battle is that trainer's payout, a change
        inside a Mart is a purchase or a sale, anything else is ``other`` (a found item sold, Pay Day, a gift). A read that is not a possible wallet, or
        a gain no single event pays (``MAX_PLAUSIBLE_PAYOUT``), is a bad decode and is thrown away rather than recorded.
        """

        if self._wallet_probe is None or not self._campaign_active(snapshot):
            return
        if self._wallet_read_frame is not None and snapshot.frame - self._wallet_read_frame < WALLET_READ_INTERVAL:
            return
        self._wallet_read_frame = snapshot.frame
        try:
            reading = self._wallet_probe()
        except Exception:
            return
        if isinstance(reading, bool) or not isinstance(reading, int) or not 0 <= reading <= MAX_WALLET:
            return
        if self._wallet is None:
            self._wallet = reading
            return
        if reading == self._wallet:
            self._wallet_candidate = None
            return
        in_mart = "MART" in str(getattr(getattr(snapshot, "player", None), "map_name", "") or "").upper()
        if reading - self._wallet > MAX_PLAUSIBLE_PAYOUT and not in_mart:
            return
        candidate, count = self._wallet_candidate or (None, 0)
        count = count + 1 if candidate == reading else 1
        self._wallet_candidate = (reading, count)
        if count < WALLET_STABLE_READS:
            return
        self._wallet_candidate = None
        delta = reading - self._wallet
        in_trainer_battle = self._battle is not None and self._battle.is_trainer
        recent_win = (
            self._last_trainer_win_frame is not None
            and snapshot.frame - self._last_trainer_win_frame <= PAYOUT_WINDOW_FRAMES
        )
        if in_mart:
            cause = "purchase" if delta < 0 else "sale"
        elif delta > 0 and (in_trainer_battle or recent_win):
            cause = "trainer_payout"
        else:
            cause = "other"
        previous, self._wallet = self._wallet, reading
        self._entry(
            "money_changed", snapshot, {"balance": reading, "previous": previous, "delta": delta, "cause": cause}
        )

    def _diff_inventory(self, snapshot) -> None:
        if not getattr(snapshot, "inventory_available", True):
            return
        inventory = getattr(snapshot, "inventory", None)
        if inventory is None:
            return
        battle = getattr(snapshot, "battle", None)
        if battle is not None and "WallyTutorial" in tuple(getattr(battle, "battle_type", ()) or ()):
            # Wally's tutorial battle swaps the real bag: ``DoWallyTutorialBagMenu`` (pokeruby and pokeemerald) saves the Items and Poké Balls pockets,
            # clears them, adds 1 Potion and 1 Poké Ball, and restores the real pockets afterwards. Runs 121421 and 143050 recorded the difference as
            # "Potion, Antidote and Poké Ball used in battle", Antidotes the bag still held at the end. Neither side of the swap is a use, and the baseline
            # stays the real bag so the restore is no change at all.
            return
        current = {item.name: int(item.quantity) for item in (*inventory.items, *inventory.poke_balls)}
        stable = self._inventory
        if stable is None:
            self._inventory = current
            return
        if current == stable:
            self._inventory_candidate = None
            return
        # A different inventory counts only once it has held: reads flicker at resets, map changes and menus.
        candidate, count = self._inventory_candidate or (None, 0)
        count = count + 1 if candidate == current else 1
        self._inventory_candidate = (current, count)
        if count < STABLE_FRAMES:
            return
        self._inventory_candidate = None
        self._inventory = current
        emptied = [name for name, before in stable.items() if before > 0 and current.get(name, 0) == 0]
        if len(emptied) >= GARBLED_INVENTORY_ITEMS:
            return
        player = getattr(snapshot, "player", None)
        if "MART" in str(getattr(player, "map_name", "") or "").upper():
            return  # a purchase or a sale, not a use
        for name, before in stable.items():
            used = before - current.get(name, 0)
            if used <= 0:
                continue
            where = "battle" if self._battle is not None else "overworld"
            record = {"item": name, "quantity": used, "where": where, "ball": name.endswith("Ball")}
            if self._battle is not None:
                self._battle.items_used.append({"item": name, "quantity": used})
            self._entry("item_used", snapshot, record)

    def _diff_encounters(self, snapshot, rules_state) -> None:
        if rules_state is None:
            return
        try:
            current = {item.location: item for item in rules_state.encounters if getattr(item, "eligible", True)}
        except (AttributeError, TypeError):
            return
        previous = self._encounters
        self._encounters = {location: item.status for location, item in current.items()}
        if previous is None:
            return
        for location, item in current.items():
            before = previous.get(location)
            if before == item.status or item.status not in BURNED_STATUSES:
                continue
            summary = self._last_battle_summary or {}
            self._entry(
                "encounter_burned",
                snapshot,
                {
                    "species": item.species,
                    "area": list(location),
                    "status": item.status,
                    "battle_outcome": summary.get("outcome"),
                    "fled_by": summary.get("fled_by"),
                    "flee_reason": summary.get("flee_reason"),
                    "last_hit": summary.get("last_hit"),
                    "items_used": summary.get("items_used"),
                },
            )
