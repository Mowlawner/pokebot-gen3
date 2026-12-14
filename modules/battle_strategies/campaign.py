"""Battle strategy owned by Campaign Progression.

Campaign battles have a different ownership contract from the older battle
modes.  In particular, a campaign turn must come from the expectiminimax
planner, even when the result is an item, switch, capture, or escape action.
Keeping this class separate from ``DefaultBattleStrategy`` makes that
contract visible in the type hierarchy and prevents a legacy selector from
being reached through ``super()``.
"""

from __future__ import annotations

import os
import pickle
import time
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

from modules.battle_observation import default_battle_recorder, observe_current_battle
from modules import battle_plan_log, battle_search_pool
from modules.battle_planner import (
    BattlePlanner,
    PlanPending,
    PlannerAction,
    PlannerConfidence,
    PlannerDecision,
    PlannerDecisionClass,
    PlannerSafety,
    finish_planner_decision,
    plan_battle_state,
)
from modules.battle_readiness import assess_battle_readiness, established_search_probability
from modules.battle_state import BattlePokemon, BattleState, get_battle_state
from modules.battle_strategies._interface import BattleStrategy, SafariTurnAction, TurnAction
from modules.battle_strategies._util import BattleStrategyUtil
from modules.battle_move_policy import choose_move_replacement
from modules.console import diagnostic_print, print_always
from modules.context import context
from modules.pokemon import LearnedMove, Move, Pokemon
from modules.pokemon_party import get_party
from modules.state_cache import state_cache
from modules.trainer_checkpoints import trainer_checkpoint_for_battle

_CAMPAIGN_PLANNER_RETRY_LIMIT = 60

# The expectiminimax search is pure and CPU-bound (up to 1.5 s per turn). Run on the emulator thread it froze every frame while it
# thought (run 17: the window hung for a second on each battle turn), so it runs on a worker thread and the battle loop advances
# frames, without input, until the answer is ready. Only the search moves: all emulator reads stay on the calling thread.
_PLAN_EXECUTOR: ThreadPoolExecutor | None = None
# A search that has not answered after this long is abandoned and decided synchronously (the search itself is bounded far below it).
_BACKGROUND_PLAN_TIMEOUT_SECONDS = 8.0
# Sleeping a few milliseconds per waiting frame hands the GIL to the search; a spinning frame loop would starve it.
_BACKGROUND_PLAN_WAIT_SLEEP_SECONDS = 0.004


@dataclass
class _PendingPlan:
    signature: tuple
    future: object
    planner_context: object
    started: float
    started_frame: int = 0
    via: str = "thread"


def _plan_executor() -> ThreadPoolExecutor:
    global _PLAN_EXECUTOR
    if _PLAN_EXECUTOR is None:
        _PLAN_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="nuzbot-battle-plan")
    return _PLAN_EXECUTOR


def _dump_planner_context(planner_context) -> None:
    """With ``NUZBOT_DUMP_PLAN_CONTEXTS=<directory>`` set, keep every campaign planner context as a pickle (``tools/audit_battle_decisions.py`` replays them)."""

    directory = os.environ.get("NUZBOT_DUMP_PLAN_CONTEXTS")
    if not directory:
        return
    try:
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"plan_{int(getattr(context, 'frame', 0) or 0):09d}.pkl")
        with open(path, "wb") as handle:
            pickle.dump(planner_context, handle)
    except Exception as error:  # a diagnostic never fails a decision
        print_always(lambda: f"PLAN_CONTEXT_DUMP_FAILED: {error!r}")


def _search_process_enabled() -> bool:
    """The campaign searches in a worker process unless ``context.campaign_search_process`` is False (it is the live-campaign path only)."""

    return (
        getattr(context, "bot_mode", None) == "Campaign Progression"
        and bool(getattr(context, "campaign_search_process", True))
        and battle_search_pool.disabled_reason() is None
    )


def _background_planning_enabled() -> bool:
    """Only the live campaign plans in the background; tests and other modes keep the synchronous path."""

    return getattr(context, "bot_mode", None) == "Campaign Progression" and bool(
        getattr(context, "campaign_background_planner", True)
    )


def _plan_signature(battle_state) -> tuple:
    """Facts that cannot change while the battle menu waits; a different value means a stale answer."""

    own = getattr(getattr(battle_state, "own_side", None), "active_battler", None)
    opponent = getattr(getattr(battle_state, "opponent", None), "active_battler", None)
    return (
        getattr(own, "party_index", None),
        getattr(own, "current_hp", None),
        getattr(opponent, "current_hp", None),
        getattr(getattr(opponent, "species", None), "name", None),
        getattr(battle_state, "current_turn", None),
        len(getattr(context, "battle_pending_switches", None) or ()),
    )


class CampaignExpectiminimaxStrategy(BattleStrategy):
    """Strict campaign strategy whose single-battle root is the planner.

    The support methods are intentionally implemented here instead of being
    inherited from a legacy strategy.  They provide the lifecycle hooks used
    by the campaign Nuzlocke policies while leaving action ownership with
    ``plan_battle_state``.
    """

    def __init__(self):
        if _search_process_enabled():
            battle_search_pool.start()  # warm the worker now, so the first search of a fight does not wait on it
        try:
            first_non_fainted = get_party().first_non_fainted
            self._first_non_fainted_party_index_before_battle = first_non_fainted.index
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            # A restored battle can be handed to the listener before the party
            # cache is readable. The active battle planner will re-read the
            # party at its own boundary; keep lifecycle construction alive.
            self._first_non_fainted_party_index_before_battle = 0
        self._last_planner_decision = None

    def allows_legacy_fallback(self) -> bool:
        return False

    def requires_planner_owned_actions(self) -> bool:
        """Require the executor to preserve the planner's selected root.

        Campaign policy and expectiminimax own the tactical choice.  The
        executor may still reject a mechanically impossible stale target, but
        it must replan at the same battle boundary instead of substituting a
        move, item, or escape action from a legacy strategy.
        """

        return True

    def party_can_battle(self) -> bool:
        return any(self.pokemon_can_battle(pokemon) for pokemon in get_party())

    def is_switch_target_valid(self, battle_state: BattleState, party_index: int) -> bool:
        return party_index in self.get_valid_switch_targets(battle_state)

    def switch_target_validation_reason(self, battle_state: BattleState, party_index: int) -> str:
        try:
            active_indices = {
                battler.party_index for battler in battle_state.own_side.active_battlers if battler is not None
            }
            if party_index in active_indices:
                return "target is already active"
            party = get_party()
            if party_index < 0 or party_index >= len(party):
                return "party slot is outside the observed party"
            target = party[party_index]
            if target.is_egg:
                return "target is an egg"
            if target.current_hp <= 0:
                return "target has 0 HP"
            if party_index not in self.get_valid_switch_targets(battle_state):
                return "target has no validated matchup against the current opponent"
            return "validated"
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError):
            return "switch validation could not read the target or matchup"

    def get_valid_switch_targets(self, battle_state: BattleState) -> tuple[int, ...]:
        try:
            return tuple(BattleStrategyUtil(battle_state).get_potential_rotation_targets(battle_state))
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return ()

    def select_valid_switch_target(self, battle_state: BattleState) -> int | None:
        targets = self.get_valid_switch_targets(battle_state)
        if not targets:
            return None
        try:
            selected = BattleStrategyUtil(battle_state).select_rotation_target(battle_state)
            return selected if selected in targets else targets[0]
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            return targets[0]

    def pokemon_can_battle(self, pokemon: Pokemon) -> bool:
        if pokemon.is_egg or not self._pokemon_has_enough_hp(pokemon):
            return False
        return any(self._move_is_usable(move) for move in pokemon.moves)

    def which_move_should_be_replaced(self, pokemon: Pokemon, new_move: Move) -> int:
        # The campaign is autonomous: it owns move learning, as it owns evolution (``owns_evolution_policy``). The profile's ``new_move``
        # (``stop`` hands the prompt to a person, ``cancel`` never learns) belongs to the modes that wait for one; honoring it here stopped
        # live run 41 in Manual mode inside an evolution scene. The block list stays the owner's: it names moves, not a way of working.
        if new_move.name in context.config.battle.banned_moves:
            context.message = f"{new_move.name} is on the block list, so {pokemon.name} will skip learning it."
            return 4
        decision = self._campaign_move_decision(pokemon, new_move)
        context.message = decision.reason
        diagnostic_print(
            lambda: (
                "BATTLE_MOVE_POLICY: "
                f"pokemon={pokemon.name!r} new_move={new_move.name!r} "
                f"replacement_index={decision.replacement_index!r} "
                f"current_score={decision.current_score!r} candidate_score={decision.candidate_score!r} "
                f"reason={decision.reason!r}"
            ),
            trace=True,
        )
        return decision.replacement_index

    @staticmethod
    def _campaign_move_decision(pokemon: Pokemon, new_move: Move):
        """Judge the new move by what it does against the opponents ahead and what the team keeps covering (``move_ranking``).

        The opponents are the active boss's roster, the next uncleared trainers and the wild table of the current map; the party's other members
        count with their real stats and moves. The generic policy answers only when the ranking cannot run (no opponent is known). The decision
        is always logged, with every set that was compared. The bounded battle search that used to decide (``battle_move_learning``) is no
        longer consulted: a set that was slow to search failed to "resolve" and was dropped, which forgot Henry's Tackle (run 221604).
        """

        banned = context.config.battle.banned_moves
        try:
            from modules.nuzlocke.campaign_controller import runtime_campaign_state
            from modules.nuzlocke.move_ranking_pool import decide, describe
            from modules.pokemon_party import get_party
            from modules.player import get_player_location

            state = runtime_campaign_state()
            try:
                current_map = get_player_location()[0]
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                current_map = None
            try:
                party = get_party()
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
                party = None  # without the party the ranking still judges the member alone
            decision, result, pool = decide(
                pokemon,
                new_move,
                party=party,
                campaign_facts=state.campaign_facts,
                current_map=current_map,
                banned=banned,
            )
            if not pool:
                raise RuntimeError("no opponent is known to judge the move against")
            print_always(lambda: describe(pokemon, new_move, result, pool))
            return decision
        except Exception as error:  # the prompt must always get an answer; the owner sees which path answered
            print_always(
                lambda: (
                    f"CAMPAIGN_MOVE_LEARNING: pokemon={getattr(pokemon, 'name', None)!r} new_move={new_move.name!r} "
                    f"model_unavailable={type(error).__name__!r} error={str(error)[:160]!r} fallback='generic policy'"
                )
            )
            return choose_move_replacement(pokemon, new_move, banned_moves=banned)

    def should_allow_evolution(self, pokemon: Pokemon, party_index: int) -> bool:
        if context.bot_mode_instance is None:
            return True
        mode = context.bot_mode_instance
        mode_decision = mode.on_pokemon_evolving_after_battle(pokemon, party_index)
        owns_policy = getattr(mode, "owns_evolution_policy", None)
        if callable(owns_policy) and owns_policy():
            return mode_decision
        return mode_decision and not context.config.battle.stop_evolution

    def should_flee_after_faint(self, battle_state: BattleState) -> bool:
        if context.config.battle.faint_action == "stop":
            context.message = "Active Pokémon fainted. Switching to manual mode."
            context.set_manual_mode()
        elif context.config.battle.faint_action == "flee":
            if battle_state.is_trainer_battle:
                context.message = (
                    "Active Pokémon fainted. `faint_action` is set to `flee`, "
                    "but this is a trainer battle. Switching to manual mode."
                )
                context.set_manual_mode()
            return True
        return not self.party_can_battle()

    def choose_new_lead_after_faint(self, battle_state: BattleState) -> int:
        new_lead: int | None = None
        new_lead_current_hp = 0
        active_indices = {
            battler.party_index
            for battler in getattr(battle_state.own_side, "active_battlers", ())
            if battler is not None
        }
        from modules.nuzlocke.benching import live_roster_facts

        party = get_party()
        roster = live_roster_facts(party, None)
        for index, pokemon in enumerate(party):
            if index in active_indices:
                continue
            if index in roster.benched and not roster.forced:
                continue  # above the level cap: benched unless nobody else is left (owner, 2026-11-30)
            if not pokemon.is_egg and pokemon.current_hp > 0 and pokemon.current_hp > new_lead_current_hp:
                new_lead = index
                new_lead_current_hp = pokemon.current_hp
        if new_lead is None:
            raise RuntimeError("no living campaign replacement is available")
        return new_lead

    def choose_new_lead_after_battle(self) -> int | None:
        party = get_party()
        if not self.pokemon_can_battle(party[self._first_non_fainted_party_index_before_battle]):
            return BattleStrategyUtil(get_battle_state()).select_rotation_target()
        return None

    def decide_turn(self, battle_state: BattleState) -> tuple[TurnAction, Optional[any]]:
        """Select the only autonomous campaign action at this boundary."""

        if getattr(context, "battle_switch_replan_required", False):
            # A switch mismatch means the planner's previous active-slot
            # projection is stale. Take one fresh observation/replan turn
            # before the normal safety boundary can request manual input.
            context.battle_switch_replan_required = False
            context.battle_switch_reconciliation_status = "replanning"
            diagnostic_print(
                lambda: (
                    "BATTLE_SWITCH_RECONCILIATION: "
                    "status='fresh_observation' action='replan' "
                    f"pending={tuple(getattr(context, 'battle_pending_switches', ()))!r}"
                ),
                trace=False,
                prefix="BATTLE_SWITCH_RECONCILIATION",
            )
            try:
                default_battle_recorder.record(observe_current_battle())
            except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError) as error:
                diagnostic_print(
                    lambda: (
                        "BATTLE_SWITCH_RECONCILIATION: "
                        f"status='fresh_observation_failed' exception_type={type(error).__name__!r}"
                    ),
                    trace=False,
                    prefix="BATTLE_SWITCH_RECONCILIATION",
                )
        return self._decide_turn_after_reconciliation(battle_state)

    def _planner_boundary_diagnostic(
        self,
        battle_state: BattleState,
        decision: PlannerDecision | None,
        *,
        branch: str,
        error: Exception | None = None,
    ) -> None:
        try:
            active = battle_state.own_side.active_battler
            opponent = getattr(getattr(battle_state, "opponent", None), "active_battler", None)
            active_identity = (
                getattr(getattr(active, "species", None), "name", None),
                getattr(active, "party_index", None),
            )
            roots = tuple(
                f"{getattr(root, 'action_kind', None)}:{getattr(root, 'action_index', None)}:{getattr(root, 'action_name', None)!r}"
                for root in getattr(getattr(decision, "stochastic_result", None), "root_evaluations", ())
            )
            if not roots:
                roots = tuple(
                    f"{getattr(candidate, 'label', None)!r}:{getattr(candidate, 'target', None)!r}"
                    for candidate in getattr(decision, "candidate_evaluations", ())
                )
            payload = (
                f"branch={branch!r} active_slot={getattr(active, 'party_index', None)!r} "
                f"active_identity={active_identity!r} legal_roots={roots!r} "
                f"active_hp={getattr(active, 'current_hp', None)!r}/{getattr(active, 'total_hp', None)!r} "
                f"opponent_hp={getattr(opponent, 'current_hp', None)!r}/{getattr(opponent, 'total_hp', None)!r} "
                f"returned_action={getattr(getattr(decision, 'action', None), 'value', None)!r} "
                f"returned_target={getattr(decision, 'target', None)!r} "
                f"classification={getattr(getattr(decision, 'classification', None), 'value', None)!r} "
                f"category={getattr(getattr(decision, 'stochastic_result', None), 'category', None)!r} "
                f"loss_probability={getattr(getattr(decision, 'stochastic_result', None), 'loss_probability', None)!r} "
                f"party_wipe_probability={getattr(getattr(decision, 'stochastic_result', None), 'party_wipe_probability', None)!r} "
                f"run_loss_probability={getattr(getattr(decision, 'stochastic_result', None), 'run_loss_probability', None)!r} "
                f"objective_failed={getattr(getattr(decision, 'stochastic_result', None), 'objective_failed', None)!r} "
                f"pending_switches={tuple(getattr(context, 'battle_pending_switches', ()))!r} "
                f"reconciliation={getattr(context, 'battle_switch_reconciliation_status', None)!r} "
                f"exception_type={type(error).__name__!r} exception={error!r}"
                if error is not None
                else (
                    f"branch={branch!r} active_slot={getattr(active, 'party_index', None)!r} "
                    f"active_identity={active_identity!r} legal_roots={roots!r} "
                    f"active_hp={getattr(active, 'current_hp', None)!r}/{getattr(active, 'total_hp', None)!r} "
                    f"opponent_hp={getattr(opponent, 'current_hp', None)!r}/{getattr(opponent, 'total_hp', None)!r} "
                    f"returned_action={getattr(getattr(decision, 'action', None), 'value', None)!r} "
                    f"returned_target={getattr(decision, 'target', None)!r} "
                    f"classification={getattr(getattr(decision, 'classification', None), 'value', None)!r} "
                    f"category={getattr(getattr(decision, 'stochastic_result', None), 'category', None)!r} "
                    f"loss_probability={getattr(getattr(decision, 'stochastic_result', None), 'loss_probability', None)!r} "
                    f"party_wipe_probability={getattr(getattr(decision, 'stochastic_result', None), 'party_wipe_probability', None)!r} "
                    f"run_loss_probability={getattr(getattr(decision, 'stochastic_result', None), 'run_loss_probability', None)!r} "
                    f"objective_failed={getattr(getattr(decision, 'stochastic_result', None), 'objective_failed', None)!r} "
                    f"pending_switches={tuple(getattr(context, 'battle_pending_switches', ()))!r} "
                    f"reconciliation={getattr(context, 'battle_switch_reconciliation_status', None)!r}"
                )
            )
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError) as diagnostic_error:
            payload = f"branch={branch!r} diagnostic_exception={type(diagnostic_error).__name__!r}"
        diagnostic_print(
            lambda: f"CAMPAIGN_PLANNER_ABORT: {payload}",
            trace=False,
            prefix="CAMPAIGN_PLANNER_ABORT",
        )

    @staticmethod
    def _planner_probability_text(result, attribute: str) -> str:
        value = established_search_probability(result, attribute)
        return f"{value:.1%}" if isinstance(value, (int, float)) else "unknown"

    @staticmethod
    def _planner_action_label(decision: PlannerDecision | None) -> str:
        if decision is None:
            return "none"
        action = getattr(getattr(decision, "action", None), "value", None)
        target = getattr(decision, "target", None)
        return f"{action or 'unknown'}({target!r})"

    @staticmethod
    def _is_empty_normalized_root(decision: PlannerDecision | None) -> bool:
        """Return whether the planner could not translate any legal root."""

        return (
            decision is not None
            and getattr(decision, "stochastic_result", None) is None
            and CampaignExpectiminimaxStrategy._turn_action_from_planner_decision(decision) is None
        )

    def _refresh_empty_root_boundary(self, battle_state: BattleState) -> BattleState | None:
        """Refresh ROM-backed battle facts once before stopping on an empty root.

        The battle handler normally observes immediately before calling the
        strategy. At battle start, however, the action callback can become
        ready in the same frame that the battler buffers and inventory cache
        finish settling. A campaign-owned refresh preserves planner ownership
        while allowing that transient boundary to become coherent.
        """

        if getattr(context, "battle_empty_root_replan_used", False):
            return None
        context.battle_empty_root_replan_used = True
        diagnostic_print(
            lambda: ("CAMPAIGN_PLANNER_REFRESH: " "status='empty_root' action='fresh_observation_replan' attempt=1"),
            trace=False,
            prefix="CAMPAIGN_PLANNER_REFRESH",
        )
        try:
            # The outer handler's observation may have populated a same-frame
            # cache before the ROM finished writing the battle structures.
            # Invalidate the live adapters before reading the retry snapshot.
            state_cache.invalidate_runtime_observations()
            observe_current_battle()
            refreshed_state = get_battle_state()
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_PLANNER_REFRESH: "
                    "status='fresh_observation_complete' "
                    f"active_slot={getattr(getattr(refreshed_state.own_side, 'active_battler', None), 'party_index', None)!r} "
                    f"opponent_hp={getattr(getattr(refreshed_state.opponent, 'active_battler', None), 'current_hp', None)!r}"
                ),
                trace=False,
                prefix="CAMPAIGN_PLANNER_REFRESH",
            )
            return refreshed_state
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError) as error:
            diagnostic_print(
                lambda: (
                    "CAMPAIGN_PLANNER_REFRESH: "
                    f"status='fresh_observation_failed' exception_type={type(error).__name__!r}"
                ),
                trace=False,
                prefix="CAMPAIGN_PLANNER_REFRESH",
            )
            return None

    @staticmethod
    def _request_planner_retry(reason: str) -> bool:
        """Keep the battle callback alive while normalized facts settle."""

        retry_count = int(getattr(context, "battle_planner_retry_count", 0) or 0)
        if retry_count >= _CAMPAIGN_PLANNER_RETRY_LIMIT:
            return False
        retry_count += 1
        context.battle_planner_retry_count = retry_count
        context.battle_planner_retry_requested = True
        context.battle_decision_source = "CAMPAIGN EXPECTIMINIMAX RETRY"
        context.battle_decision_detail = (
            f"planner boundary unavailable ({reason}); "
            f"waiting for a fresh battle snapshot ({retry_count}/{_CAMPAIGN_PLANNER_RETRY_LIMIT})"
        )
        context.message = f"CAMPAIGN EXPECTIMINIMAX RETRY: {context.battle_decision_detail}"
        diagnostic_print(
            lambda: (
                "CAMPAIGN_PLANNER_RETRY: "
                f"reason={reason!r} retry={retry_count!r} limit={_CAMPAIGN_PLANNER_RETRY_LIMIT!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_PLANNER_RETRY:",
        )
        return True

    @staticmethod
    def _background_plan_timeout(planner_context) -> float:
        """How long to wait for a background search before giving up on it: longer than the search's own wall-clock ceiling.

        The campaign search ends by its own CPU budget or its wall ceiling (8 s, three times that for a boss), whichever comes first. Waiting a flat
        8 s abandoned every boss search a moment before it answered and ran it again on the frame thread: five to eight freezes of 9 to 10 seconds in
        every Roxanne fight (Ruby v8, Emerald e1 and e4, each with ``search still unanswered after 8.0s``). The wait costs no frames: the game idles.
        """

        scale = max(1.0, float(getattr(planner_context, "search_budget_scale", 1.0) or 1.0))
        return _BACKGROUND_PLAN_TIMEOUT_SECONDS * scale + 2.0

    def _plan_without_blocking(self, battle_state: BattleState, *, incoming_opponent=None, free_switch: bool = False):
        """The planner decision for this boundary; raises ``PlanPending`` while a background search is still running.

        ``incoming_opponent`` and ``free_switch`` ask the trainer replacement prompt's question (the next trainer Pokémon, answered before it
        acts). That search used to run on the frame thread: a prompt stalled the game for 1.6 s in run 085045. It now waits on the worker like
        an ordinary turn, under its own signature so a pending answer is never mistaken for the action menu's.
        """

        # A decision an earlier step of this same boundary already paid for (the experience-delivery check reads the planner's own answer to
        # decide whether the trainee fights on) is reused, never searched for a second time.
        prefetched = getattr(self, "_prefetched_plan", None)
        if prefetched is not None and not free_switch:
            self._prefetched_plan = None
            if prefetched[0] == _plan_signature(battle_state):
                return prefetched[1]
        if not _background_planning_enabled():
            return plan_battle_state(
                battle_state,
                default_battle_recorder.knowledge,
                incoming_opponent=incoming_opponent,
                free_switch=free_switch,
            )
        signature = _plan_signature(battle_state)
        if free_switch:
            signature = signature + (
                "free_switch",
                getattr(getattr(incoming_opponent, "species", None), "name", None),
                getattr(incoming_opponent, "index", None),
            )
        pending: _PendingPlan | None = getattr(self, "_pending_plan", None)
        if pending is not None:
            self._pending_plan = None
            age = time.monotonic() - pending.started
            if pending.signature != signature:
                diagnostic_print(
                    lambda: "CAMPAIGN_BACKGROUND_PLAN: discarded a stale search (the battle state changed)",
                    trace=True,
                    prefix="CAMPAIGN_BACKGROUND_PLAN",
                )
            elif not pending.future.done():
                if age <= self._background_plan_timeout(pending.planner_context):
                    self._pending_plan = pending
                    raise PlanPending
                print_always(
                    lambda: (
                        f"CAMPAIGN_BACKGROUND_PLAN: search still unanswered after {age:.1f}s; "
                        "abandoning it and deciding synchronously"
                    )
                )
                return plan_battle_state(
                    battle_state,
                    default_battle_recorder.knowledge,
                    incoming_opponent=incoming_opponent,
                    free_switch=free_switch,
                )
            else:
                try:
                    decision = pending.future.result()
                except Exception as error:
                    # A worker process that died or could not return its answer: the pool is switched off and the thread path decides this turn.
                    battle_search_pool.disable(f"search failed: {type(error).__name__}: {str(error)[:120]}")
                    print_always(
                        lambda: f"BATTLE_SEARCH_POOL: worker search failed ({error!r}); using the thread path from now on"
                    )
                    return plan_battle_state(
                        battle_state,
                        default_battle_recorder.knowledge,
                        incoming_opponent=incoming_opponent,
                        free_switch=free_switch,
                    )
                finish_planner_decision(decision, pending.planner_context)
                # How long the battle menu waited for this answer: the game idles (frames, no input) until the search returns, which is the
                # in-battle "standing around" a viewer sees. Run 74's wild battles had 22% of their frames in unusually long waits at this point.
                print_always(
                    lambda: (
                        "BATTLE_PLAN_LATENCY: "
                        f"wall_s={age:.2f} via={pending.via} frames={max(0, int(getattr(context, 'frame', 0) or 0) - pending.started_frame)} "
                        f"objective={getattr(pending.planner_context, 'battle_objective', None)!r}"
                    )
                )
                return decision

        def run(planner_context):
            _dump_planner_context(planner_context)
            # A capture search calls back into live reads (ball multipliers read the map and the Pokédex); it stays synchronous.
            if getattr(planner_context, "capture_probability_for_state", None) is not None:
                return BattlePlanner().plan(planner_context)
            future = battle_search_pool.submit(planner_context) if _search_process_enabled() else None
            via = "process"
            if future is None:
                future, via = _plan_executor().submit(BattlePlanner().plan, planner_context), "thread"
            self._pending_plan = _PendingPlan(
                signature, future, planner_context, time.monotonic(), int(getattr(context, "frame", 0) or 0), via
            )
            raise PlanPending

        return plan_battle_state(
            battle_state,
            default_battle_recorder.knowledge,
            incoming_opponent=incoming_opponent,
            free_switch=free_switch,
            planner_runner=run,
        )

    @staticmethod
    def _wait_for_background_plan():
        """Advance a frame without input while the search runs (the executor's existing retry transport)."""

        context.battle_planner_retry_requested = True
        context.battle_decision_source = "CAMPAIGN EXPECTIMINIMAX PLANNING"
        context.battle_decision_detail = "expectiminimax is searching on a worker thread; frames keep rendering"
        time.sleep(_BACKGROUND_PLAN_WAIT_SLEEP_SECONDS)
        return TurnAction.switch_to_manual()

    @staticmethod
    def _note_band_catchup_switch(battle_state: BattleState, decision) -> None:
        """Log a switch away from the under-band trainee that opened the fight (``NUZLOCKE_BAND_CATCHUP_TAG``). Never raises."""

        try:
            if getattr(getattr(decision, "action", None), "name", None) != "SwitchPokemon":
                return
            active = battle_state.own_side.active_battler
            foe = battle_state.opponent.active_battler
            target = getattr(decision, "target", None)
            from modules.battle_planner import BattlePlanner

            BattlePlanner._note_band_catchup_tag(
                SimpleNamespace(
                    active_party_index=int(active.party_index),
                    active_name=getattr(active, "nickname", None) or active.species.name,
                    opponent_name=foe.species.name,
                ),
                SimpleNamespace(party_index=target, name=None),
            )
        except (AttributeError, KeyError, TypeError, ValueError, IndexError, ImportError):
            return

    @staticmethod
    def _note_boss_fight_turn(battle_state: BattleState) -> None:
        """Note who is on the field against which boss Pokémon, for the plan-vs-fight report (``boss_fight_log``). Never raises."""

        try:
            plan = getattr(context, "campaign_boss_plan", None)
            if plan is None or not getattr(battle_state, "is_trainer_battle", False):
                return
            from modules.nuzlocke import boss_fight_log

            foe = battle_state.opponent.active_battler
            active = battle_state.own_side.active_battler
            boss_fight_log.note_turn(
                plan,
                foe.species.name,
                int(foe.level),
                int(active.party_index),
                f"{getattr(active, 'nickname', None) or active.species.name} ({active.species.name})",
            )
        except (AttributeError, KeyError, TypeError, ValueError, IndexError):
            return

    def _decide_turn_after_reconciliation(self, battle_state: BattleState):

        planner_error = None
        try:
            planner_decision = self._plan_without_blocking(battle_state)
        except PlanPending:
            return self._wait_for_background_plan()
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError) as error:
            planner_error = error
            self._planner_boundary_diagnostic(
                battle_state,
                None,
                branch="planner_exception",
                error=error,
            )
            planner_decision = PlannerDecision(
                PlannerAction.AbortForSafety,
                confidence=PlannerConfidence.INSUFFICIENT,
                rationale=(
                    "Expectiminimax could not normalize the current campaign battle boundary: "
                    f"{type(error).__name__}: {error}"
                ),
                safety=PlannerSafety.UNSAFE_OR_UNCERTAIN,
                evaluation_method="expectiminimax",
            )

        if (planner_error is not None or self._is_empty_normalized_root(planner_decision)) and not getattr(
            context, "battle_planner_retry_requested", False
        ):
            refreshed_state = self._refresh_empty_root_boundary(battle_state)
            if refreshed_state is not None:
                return self._decide_turn_after_reconciliation(refreshed_state)

        self._last_planner_decision = planner_decision
        if getattr(getattr(planner_decision, "action", None), "name", None) == "RunAway":
            # Why the player is running, for the chronicle's account of a flight (``battle_plan_log.take_flee``).
            battle_plan_log.note_flee(
                getattr(planner_decision, "flee_reason", None),
                getattr(planner_decision, "rationale", None),
                getattr(context, "frame", None),
            )
        battle_plan = getattr(planner_decision, "battle_plan", None)
        if battle_plan is not None:
            # The intent behind this turn's action: the status panel shows it and the chronicle records it (``battle_plan_log``).
            battle_plan_log.publish(battle_plan, frame=getattr(context, "frame", None))
        self._note_boss_fight_turn(battle_state)
        self._note_band_catchup_switch(battle_state, planner_decision)
        context.battle_evaluation_method = getattr(planner_decision, "evaluation_method", "expectiminimax")
        stochastic_result = getattr(planner_decision, "stochastic_result", None)
        if stochastic_result is not None and getattr(battle_state, "is_trainer_battle", False):
            checkpoint = trainer_checkpoint_for_battle(
                battle_state,
                getattr(getattr(battle_state, "opponent", None), "active_battler", None),
            )
            context.battle_readiness = assess_battle_readiness(checkpoint, stochastic_result)
            diagnostic_print(
                lambda: (
                    "BATTLE_READINESS: "
                    f"checkpoint={getattr(checkpoint, 'checkpoint_id', None)!r} "
                    f"status={context.battle_readiness.status.value!r} "
                    f"win_probability={self._planner_probability_text(stochastic_result, 'win_probability')!r} "
                    f"catastrophic_probability={self._planner_probability_text(stochastic_result, 'catastrophic_probability')!r} "
                    f"category={getattr(getattr(stochastic_result, 'category', None), 'value', None)!r}"
                ),
                trace=True,
            )

        classification = getattr(planner_decision, "classification", None)
        safe = bool(getattr(planner_decision, "is_safe_to_execute", False))
        if classification is None and safe:
            classification = PlannerDecisionClass.SAFE
        planner_action = self._turn_action_from_planner_decision(planner_decision)
        confidence = getattr(planner_decision, "confidence", PlannerConfidence.INSUFFICIENT)
        stochastic_category = getattr(getattr(stochastic_result, "category", None), "value", None)
        # ``is_autonomous_root`` is the search result's explicit contract for
        # a concrete legal root that may own the next live action.  Do not add
        # the planner confidence threshold here: defeat/training results are
        # intentionally executable even when their only line ends in an
        # active faint or party wipe, so Emerald can resolve the loss and the
        # campaign recovery path can restart the run.  Confidence remains
        # relevant to classification and diagnostics, while missing roots,
        # untranslatable roots, and known objective failure still stop below.
        autonomous_root_allowed = bool(
            stochastic_result is not None and getattr(stochastic_result, "is_autonomous_root", False)
        )
        accepted = (safe or autonomous_root_allowed) and planner_action is not None
        diagnostic_print(
            lambda: (
                "CAMPAIGN_BATTLE_PLANNER: "
                f"classification={getattr(classification, 'name', classification)} "
                f"action={planner_decision.action.value} target={planner_decision.target!r} "
                f"confidence={getattr(confidence, 'value', confidence)} "
                f"projection_safe={getattr(stochastic_result, 'projection_safe', None)!r} "
                f"autonomous_root={autonomous_root_allowed!r} "
                f"accepted={accepted} "
                f"rationale={getattr(planner_decision, 'rationale', None)!r}"
            ),
            trace=True,
        )
        if accepted:
            context.battle_decision_source = (
                "CAMPAIGN EXPECTIMINIMAX" if safe else "CAMPAIGN EXPECTIMINIMAX BEST_AVAILABLE"
            )
            rationale = getattr(planner_decision, "rationale", "planner-selected action")
            context.battle_decision_detail = (
                f"classification={classification.name}; "
                f"category={stochastic_category!r}; "
                f"projection_safe={getattr(stochastic_result, 'projection_safe', None)!r}; {rationale}"
            )
            context.message = f"CAMPAIGN EXPECTIMINIMAX: {self._planner_action_name(planner_decision)} — {rationale}"
            return planner_action

        if planner_error is not None:
            abort_branch = "planner_exception"
        elif getattr(planner_decision, "stochastic_result", None) is None:
            abort_branch = "no_legal_normalized_root"
        elif planner_action is None:
            abort_branch = "returned_root_not_executable"
        else:
            abort_branch = "safety_rejection"
        if abort_branch in {"planner_exception", "no_legal_normalized_root"}:
            retry_reason = "planner exception" if abort_branch == "planner_exception" else "no normalized legal root"
            if self._request_planner_retry(retry_reason):
                return TurnAction.switch_to_manual()
        self._planner_boundary_diagnostic(
            battle_state,
            planner_decision,
            branch=abort_branch,
        )
        context.battle_decision_source = "CAMPAIGN EXPECTIMINIMAX STOP"
        action_label = self._planner_action_label(planner_decision)
        if abort_branch == "planner_exception":
            detail = (
                f"planner exception {type(planner_error).__name__}: {planner_error}; "
                "no normalized legal planner root was returned"
            )
        elif abort_branch == "no_legal_normalized_root":
            facts = tuple(
                f"{candidate.label}={candidate.available!r}"
                for candidate in getattr(planner_decision, "candidate_evaluations", ())
            )
            detail = (
                "no normalized legal planner root was returned; "
                f"planner_rationale={getattr(planner_decision, 'rationale', '')!r}; "
                f"candidate_inventory={facts!r}"
            )
        elif abort_branch == "returned_root_not_executable":
            detail = f"planner returned {action_label}, but it could not be translated into a battle action"
        else:
            detail = (
                f"safety rejection of legal root {action_label}; "
                f"classification={getattr(classification, 'value', classification)!r}; "
                f"category={stochastic_category!r}; "
                f"projection_safe={getattr(stochastic_result, 'projection_safe', None)!r}; "
                f"loss_probability={getattr(stochastic_result, 'loss_probability', None)!r}; "
                f"party_wipe_probability={getattr(stochastic_result, 'party_wipe_probability', None)!r}; "
                f"objective_failed={getattr(stochastic_result, 'objective_failed', None)!r}"
            )
        context.battle_decision_detail = detail
        context.message = f"CAMPAIGN EXPECTIMINIMAX STOP: {detail}"
        return TurnAction.switch_to_manual()

    @staticmethod
    def _planner_action_name(planner_decision) -> str:
        if planner_decision.action is PlannerAction.UseMove:
            return getattr(planner_decision, "rationale", "").split(":", 1)[0] or str(planner_decision.target)
        return planner_decision.action.value

    @staticmethod
    def _turn_action_from_planner_decision(planner_decision):
        match planner_decision.action:
            case PlannerAction.UseMove:
                return TurnAction.use_move(planner_decision.target)
            case PlannerAction.SwitchPokemon:
                return TurnAction.rotate_lead(planner_decision.target)
            case PlannerAction.UseItem:
                target = getattr(planner_decision, "target", None)
                if isinstance(target, tuple):
                    item, party_index = target
                    if (
                        getattr(getattr(item, "battle_use", None), "value", None) == "catch"
                        or "ball" in str(getattr(item, "name", "")).casefold()
                    ):
                        return TurnAction.use_item(item)
                    return TurnAction.use_item_on(item, party_index)
                return TurnAction.use_item(target)
            case PlannerAction.RunAway:
                return TurnAction.run_away()
        return None

    def decide_turn_in_double_battle(self, battle_state: BattleState, battler_index: int):
        """Choose one slot of the conservative joint double-battle plan.

        The action-selection loop asks once per slot.  The joint plan is rebuilt
        from the same battle state for each request, so both answers describe one
        assignment (see ``modules/battle_double_planner.py``).  When no joint
        action keeps every slot alive, the best-rated assignment is still played (the fight cannot be left) and the risk is logged; the
        turn stops for review only when no assignment exists at all.
        """

        plan = self._double_battle_plan(battle_state)
        action = None if plan is None else plan.actions.get(battler_index)
        if plan is not None and plan.ok and action is not None:
            return self._double_turn_action(plan, action, battle_state)
        if plan is not None and action is not None and plan.rating is not None:
            # The planner found its best joint assignment but judged that a slot could still faint against the foes' strongest focused
            # response. The fight is already under way and cannot be left, and a stop here ends an autonomous run in Manual mode (live run
            # 45, the Gina and Mia double battle). Play the assignment the planner rated best, and say plainly that it is a risk.
            reason = plan.stop_reason or "the best joint assignment is not fully safe"
            print_always(
                lambda: (
                    f"CAMPAIGN_DOUBLE_PLANNER_RISK: slot={battler_index!r} proceeding={getattr(action, 'description', action)!r} "
                    f"reason={reason!r}"
                )
            )
            turn = self._double_turn_action(plan, action, battle_state)
            context.battle_decision_detail = f"{context.battle_decision_detail}; RISK ACCEPTED: {reason}"
            return turn

        reason = (
            "double-battle planner could not be built from the live battle state"
            if plan is None
            else (plan.stop_reason or f"no joint action was established for slot {battler_index}")
        )
        context.battle_decision_source = "CAMPAIGN DOUBLE PLANNER STOP"
        context.battle_decision_detail = reason
        context.message = f"CAMPAIGN DOUBLE PLANNER STOP: {reason}"
        diagnostic_print(
            lambda: f"CAMPAIGN_DOUBLE_PLANNER_STOP: slot={battler_index!r} reason={reason!r}",
            prefix="CAMPAIGN_DOUBLE_PLANNER_STOP:",
        )
        return TurnAction.switch_to_manual()

    @staticmethod
    def _cap_overshoot_predicate(battle_state: BattleState, foes: dict):
        """``risky(pokemon)``: whether a switch-in's share of the foes' experience would pass the level cap (it would be benched).

        The share is half the largest foe reward: the switch-in and one other participant split it. It is only a preference for the double
        planner (a switch-in with room ranks above an equally safe one without), never a veto: run 71's gym trainer fight put a Lv15 member
        at the cap over it because the planner knew nothing of the cap.
        """

        try:
            from modules.battle_strategies.nuzlocke_level_balancing import (
                _active_level_cap,
                _encounter_experience_reward,
            )
            from modules.nuzlocke.level_cap import experience_remaining_in_cap

            cap = _active_level_cap()
            if cap is None:
                return None
            reward = max(
                (_encounter_experience_reward(battle_state, opponent=foe) or 0 for foe in foes.values()), default=0
            )
            share = reward // 2
            if share <= 0:
                return None

            def risky(pokemon) -> bool:
                room = experience_remaining_in_cap(pokemon, cap)
                return room is not None and room < share

            return risky
        except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
            return None

    def _double_battle_plan(self, battle_state: BattleState):
        from modules.battle_double_planner import plan_double_battle

        try:
            own_side = battle_state.own_side
            opponent_side = battle_state.opponent
            own = {
                slot: battler
                for slot, battler in ((0, own_side.left_battler), (1, own_side.right_battler))
                if battler is not None and getattr(battler, "current_hp", 0) > 0
            }
            foes = {
                label: battler
                for label, battler in (("left", opponent_side.left_battler), ("right", opponent_side.right_battler))
                if battler is not None and getattr(battler, "current_hp", 0) > 0
            }
            active = {
                getattr(battler, "party_index", None)
                for battler in (own_side.left_battler, own_side.right_battler)
                if battler is not None
            }
            party = get_party()
            from modules.nuzlocke.benching import live_roster_facts

            roster = live_roster_facts(party, None)
            bench = [
                (index, pokemon)
                for index, pokemon in enumerate(party)
                if index not in active and self.pokemon_can_battle(pokemon)
                # Members above the level cap are benched (owner, 2026-11-30), unless nobody else is left.
                and (index not in roster.benched or roster.forced)
            ]
            util = BattleStrategyUtil(battle_state)
            plan = plan_double_battle(
                own,
                foes,
                bench=bench,
                damage=util.calculate_move_damage_range,
                banned_moves=getattr(context.config.battle, "banned_moves", ()),
                risky=self._cap_overshoot_predicate(battle_state, foes),
            )
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError):
            return None
        diagnostic_print(
            lambda: (
                "CAMPAIGN_DOUBLE_PLAN: "
                f"ok={plan.ok!r} stop={plan.stop_reason!r} notes={plan.notes!r} "
                f"rating={plan.rating!r} "
                f"actions={ {slot: action.description for slot, action in plan.actions.items()}!r}"
            ),
            trace=True,
            prefix="CAMPAIGN_DOUBLE_PLAN:",
        )
        return plan

    @staticmethod
    def _double_turn_action(plan, action, battle_state: BattleState):
        from modules.battle_double_planner import DoubleSwitch

        rating = plan.rating
        context.battle_decision_source = "CAMPAIGN DOUBLE PLANNER"
        margin = f"; modeled worst-case margin {rating.minimum_margin} HP" if rating is not None else ""
        removed = f"; removes {rating.removed_foes} foe(s) before they act" if rating and rating.removed_foes else ""
        if isinstance(action, DoubleSwitch):
            context.battle_decision_detail = f"{action.description} so the slot survives the joint response{margin}"
            context.message = f"CAMPAIGN DOUBLE PLANNER: {action.description}"
            return TurnAction.rotate_lead(action.party_index)
        context.battle_decision_detail = f"{action.description}{removed}{margin}"
        context.message = f"CAMPAIGN DOUBLE PLANNER: {action.description}"
        if action.target == "right":
            return TurnAction.use_move_against_right_side_opponent(action.move_index)
        return TurnAction.use_move(action.move_index)

    def decide_turn_in_safari_zone(self, battle_state: BattleState):
        return SafariTurnAction.switch_to_manual()

    def _move_is_usable(self, move: LearnedMove):
        # Bide and Nature Power are attacks the planner models (``battle_move_resolution``): a member whose only attack is one of them can battle.
        from modules.nuzlocke.tag_only import move_can_attack

        return move_can_attack(move, context.config.battle.banned_moves)

    def _pokemon_has_enough_hp(self, pokemon: Pokemon | BattlePokemon):
        return pokemon.current_hp_percentage > context.config.battle.hp_threshold
