"""The campaign search budget is CPU time, and an unresolved switch does not beat a clearly better, safe attack."""

from dataclasses import replace
from unittest.mock import patch

import modules.battle_expectiminimax as search_module
import modules.battle_planner as planner_module
from modules.battle_planner import (
    BattlePlanner,
    PlannerContext,
    PlannerMove,
    PlannerOpponentMove,
    PlannerSwitch,
)


def _context(**overrides):
    values = dict(
        active_name="Mudkip",
        active_hp=27,
        active_max_hp=27,
        opponent_name="Taillow",
        opponent_hp=15,
        opponent_max_hp=15,
        moves=(PlannerMove(0, "Tackle", 5, 6),),
        switches=(
            PlannerSwitch(1, "Zigzagoon", 17, 17, 5, moves=(PlannerMove(0, "Tackle", 3, 4),), speed=10),
            PlannerSwitch(2, "Wurmple", 18, 18, 4, moves=(PlannerMove(0, "Tackle", 3, 4),), speed=7),
        ),
        opponent_moves=(PlannerOpponentMove("Peck", 3, 4, accuracy=1.0, critical_damage_max=8),),
        active_speed=12,
        opponent_speed=14,
        is_trainer=True,
        can_switch=True,
        campaign_owned=True,
        opponent_response_facts_complete=True,
        battle_objective="defeat",
        active_party_index=0,
    )
    values.update(overrides)
    return PlannerContext(**values)


def _search(config, **overrides):
    from modules.battle_planner import search_planner_context

    return search_planner_context(_context(**overrides), config=config)


# -- CPU-time budget ---------------------------------------------------------------------------------------------------


class _Clock:
    def __init__(self, step):
        self.now = 0.0
        self.step = step

    def __call__(self):
        self.now += self.step
        return self.now


def test_a_cpu_time_budget_ignores_wall_clock_time_that_passes_while_the_thread_is_starved():
    base = replace(planner_module._CAMPAIGN_SEARCH_CONFIG, max_nodes=3_000, max_wall_seconds=None)
    # Wall-clock time races ahead (a starved thread) while the thread's own CPU clock barely moves.
    with patch.object(search_module, "monotonic", _Clock(0.5)), patch.object(search_module, "thread_time", lambda: 0.0):
        cpu = _search(replace(base, cpu_time_budget=True))
        wall = _search(replace(base, cpu_time_budget=False))
    assert wall.budget_exhaustion == "time"
    assert cpu.budget_exhaustion != "time"


def test_the_wall_clock_ceiling_still_stops_a_search_whose_cpu_clock_never_advances():
    base = replace(planner_module._CAMPAIGN_SEARCH_CONFIG, max_nodes=3_000, cpu_time_budget=True, max_wall_seconds=2.0)
    with patch.object(search_module, "monotonic", _Clock(0.5)), patch.object(search_module, "thread_time", lambda: 0.0):
        result = _search(base)
    assert result.budget_exhaustion == "time"


def test_the_campaign_search_uses_a_cpu_time_budget_with_a_wall_ceiling():
    config = planner_module._CAMPAIGN_SEARCH_CONFIG
    assert config.cpu_time_budget is True
    assert config.max_wall_seconds is not None and config.max_wall_seconds > config.max_duration_seconds * 3


# -- selection ---------------------------------------------------------------------------------------------------------


def _quirky_key(value, *, category=None, prefer_unresolved=False, objective=None, faint_limit=None):
    """Reproduce the live ranking quirk: the attack root counts as 'not projection safe', every switch as safe."""

    projection_rank = 0 if value.objective_progress >= 0.30 else 1
    return (2, projection_rank, value.score, 0.0, 0.0, 0.0, 0.0)


def _plan(margin, **overrides):
    config = replace(planner_module._CAMPAIGN_SEARCH_CONFIG, attack_over_switch_margin=margin)
    with patch.object(search_module, "_value_selection_key", _quirky_key):
        return search_module_plan(config, **overrides)


def search_module_plan(config, **overrides):
    from modules.battle_planner import search_planner_context

    return search_planner_context(_context(**overrides), config=config)


def test_without_the_margin_the_quirk_reproduces_a_switch_over_a_much_better_attack():
    result = _plan(None)
    assert result.action_kind == "switch"


def test_a_clearly_better_safe_attack_beats_an_unresolved_switch():
    result = _plan(40.0)
    assert result.action_kind == "move"


def test_a_lead_that_is_not_clearly_better_is_not_overridden():
    # The attack leads by about 62; a margin of 200 leaves the ranking unchanged.
    assert _plan(200.0).action_kind == "switch"


def test_no_override_when_the_foe_s_response_cannot_be_bounded_or_the_active_may_not_survive_it():
    assert _plan(40.0, opponent_response_facts_complete=False).action_kind == "switch"
    # The strongest known critical hit (30) reaches the active's HP (27).
    deadly = (PlannerOpponentMove("Peck", 3, 4, accuracy=1.0, critical_damage_max=30),)
    assert _plan(40.0, opponent_moves=deadly).action_kind == "switch"


def test_the_override_never_applies_to_capture_or_avoidance_objectives():
    assert _plan(40.0, battle_objective="avoid").action_kind != "move"


# -- the override itself, on synthetic roots ---------------------------------------------------------------------------------


def _root(kind, index, score, **risk):
    from types import SimpleNamespace

    value = SimpleNamespace(
        score=score,
        objective_failed=False,
        active_faint=0.0,
        party_wipe=0.0,
        run_loss=0.0,
        loss=0.0,
        encounter_loss=0.0,
    )
    for name, amount in risk.items():
        setattr(value, name, amount)
    return (value, kind, index, f"{kind}{index}", None, None)


def _state(**overrides):
    from types import SimpleNamespace

    values = dict(
        campaign_owned=True,
        battle_objective="defeat",
        response_facts_complete=True,
        player_hp=27,
        player_moves=(SimpleNamespace(index=0, damage_max=6), SimpleNamespace(index=1, damage_max=0)),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _choose(state, candidates, selected, ceiling=8, margin=100.0):
    from modules.battle_expectiminimax import Expectiminimax, SearchConfig

    search = Expectiminimax(SearchConfig(attack_over_switch_margin=margin))
    with patch.object(Expectiminimax, "_response_ceiling", staticmethod(lambda _state: ceiling)):
        return search._prefer_clearly_better_attack(state, candidates, selected)


def test_override_picks_the_best_qualifying_damaging_move():
    switch, tackle, better = _root("switch", 1, -600.0), _root("move", 0, 50.0), _root("move", 0, 80.0)
    assert _choose(_state(), [switch, tackle], switch) is tackle
    assert _choose(_state(), [switch, tackle, better], switch) is better


def test_override_requires_survival_a_complete_foe_a_defeat_objective_and_safe_risks():
    switch, tackle = _root("switch", 1, -600.0), _root("move", 0, 50.0)
    assert (
        _choose(_state(), [switch, tackle], switch, ceiling=27) is switch
    )  # the worst known response can faint the active
    assert _choose(_state(response_facts_complete=False), [switch, tackle], switch) is switch
    assert _choose(_state(battle_objective="capture"), [switch, tackle], switch) is switch
    assert _choose(_state(battle_objective="avoid"), [switch, tackle], switch) is switch
    assert _choose(_state(campaign_owned=False), [switch, tackle], switch) is switch
    risky = _root("move", 0, 50.0, active_faint=0.2)
    assert _choose(_state(), [switch, risky], switch) is switch


def test_override_ignores_status_moves_and_a_selected_move():
    switch = _root("switch", 1, -600.0)
    status_move = _root("move", 1, 50.0)  # index 1 deals no damage
    assert _choose(_state(), [switch, status_move], switch) is switch
    selected_move = _root("move", 0, -5.0)
    assert _choose(_state(), [selected_move, _root("move", 0, 90.0)], selected_move) is selected_move


def test_an_attack_that_is_better_on_every_probability_replaces_an_item_even_when_a_crit_could_reach_the_active():
    # Run 085045: Scratch 3.0% faint / 97% win / score 94,151 against Potion 5.5% / 95% / 89,039, with the foe's critical ceiling above the active's HP.
    potion = _root("item", 0, 89039.0, active_faint=0.055, win=0.95)
    scratch = _root("move", 0, 94151.0, active_faint=0.030, win=0.97)
    assert _choose(_state(player_hp=15), [scratch, potion], potion, ceiling=18) is scratch


def test_in_that_band_an_attack_must_be_better_on_faint_and_win_not_just_score():
    potion = _root("item", 0, 89039.0, active_faint=0.030, win=0.97)
    riskier = _root("move", 0, 94151.0, active_faint=0.055, win=0.95)
    assert _choose(_state(player_hp=15), [riskier, potion], potion, ceiling=18) is potion
    equal_risk = _root("move", 0, 94151.0, active_faint=0.030, win=0.97)
    assert _choose(_state(player_hp=15), [equal_risk, potion], potion, ceiling=18) is potion
