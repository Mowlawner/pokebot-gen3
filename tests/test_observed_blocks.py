from types import SimpleNamespace

import pytest

from modules.agent_control import AgentControlLoop
from modules.goals import NavigationGoal, ReachWarp
from modules.interaction_state import InteractionType
from modules.navigation import NavigationAction, NavigationActionType
from modules.map_path import Direction
from modules.nuzlocke import observed_blocks as ob

OLDALE, ROUTE102 = (0, 10), (0, 17)
STEP = ((OLDALE, (1, 10)), (OLDALE, (0, 10)))


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    ob.reset_store()
    monkeypatch.setattr(ob, "campaign_snapshot", lambda: (("sig", 0), (("pokedex_received", False),)))
    yield
    ob.reset_store()


def interrupt(count, goal_map=ROUTE102, step=STEP, map_id=OLDALE, signature="s0", facts=()):
    store = ob.get_store()
    block = None
    for _ in range(count):
        block = store.note_script_interrupt(step, map_id, goal_map, signature=signature, facts=facts)
    return block


def test_the_same_step_ending_in_a_script_repeatedly_becomes_a_learned_block():
    assert interrupt(2) is None
    block = interrupt(1)
    assert block is not None and (block.from_map, block.to_map) == (OLDALE, ROUTE102)
    assert ob.get_store().route_is_blocked([(0, 9), OLDALE, ROUTE102, (0, 18)]) is block


def test_leaving_the_map_clears_the_attempts_so_a_crossing_that_worked_is_not_a_block():
    interrupt(2)
    ob.get_store().note_observed_map(ROUTE102)
    assert interrupt(1) is None


def test_a_step_with_no_known_goal_map_never_becomes_a_block():
    assert interrupt(6, goal_map=None) is None


def test_a_learned_block_expires_when_the_campaign_facts_change_and_names_what_changed():
    store = ob.get_store()
    interrupt(3, signature=(("pokedex_received", False),), facts=(("pokedex_received", False), ("rival_met", True)))
    assert store.route_is_blocked([OLDALE, ROUTE102]) is not None
    lifted = store.refresh((("pokedex_received", True),), (("pokedex_received", True), ("rival_met", True)))
    assert len(lifted) == 1 and lifted[0].changed_facts == ("pokedex_received",)
    assert store.route_is_blocked([OLDALE, ROUTE102]) is None
    # It may be learned again from scratch.
    assert interrupt(3, signature=(("pokedex_received", True),)) is not None


def test_an_unknown_snapshot_keeps_the_block_conservative():
    store = ob.get_store()
    interrupt(3, signature=None)
    assert store.refresh(None, ()) == ()
    assert store.route_is_blocked([OLDALE, ROUTE102]) is not None


def fake_loop(step_goal_map=ROUTE102, action_type=NavigationActionType.MOVE):
    action = NavigationAction(action_type, Direction.West, (OLDALE, (1, 10)), (OLDALE, (0, 10)))
    goal = NavigationGoal(ReachWarp(destination_map=step_goal_map, destination=None, warp=None))
    reports = []
    return (
        SimpleNamespace(
            _cached_actions=(action,),
            _cached_action_index=0,
            _cached_goal=goal,
            _goal=goal,
            _report=reports.append,
            _explain_observed_block=AgentControlLoop._explain_observed_block,
        ),
        reports,
    )


def test_the_loop_raises_once_a_step_has_ended_in_a_script_three_times():
    loop, reports = fake_loop()
    note = AgentControlLoop._note_script_interrupted_step
    note(loop, InteractionType.DIALOGUE)
    note(loop, InteractionType.DIALOGUE)
    with pytest.raises(ob.NavigationBoundaryBlocked) as raised:
        note(loop, InteractionType.DIALOGUE)
    assert raised.value.block.to_map == ROUTE102
    assert any("OBSERVED_BLOCK" in line for line in reports)


def test_a_battle_never_counts_toward_a_block_and_non_move_steps_are_ignored():
    note = AgentControlLoop._note_script_interrupted_step
    loop, _ = fake_loop()
    for _ in range(6):
        note(loop, InteractionType.BATTLE)
    waiting, _ = fake_loop(action_type=NavigationActionType.WARP)
    for _ in range(6):
        note(waiting, InteractionType.DIALOGUE)
    assert ob.get_store().blocks == []


def test_the_runtime_reachability_check_refuses_a_map_behind_a_learned_block(monkeypatch):
    from modules.nuzlocke import campaign_controller, campaign_reachability, resource_runtime
    from modules.nuzlocke.campaign_reachability import CampaignReachability, CampaignReachabilityStatus

    monkeypatch.setattr(campaign_controller, "runtime_campaign_state", lambda: object())
    route = SimpleNamespace(maps=((0, 9), OLDALE, ROUTE102, (24, 11)))
    monkeypatch.setattr(
        campaign_reachability,
        "assess_campaign_reachability",
        lambda state, destination, **kwargs: CampaignReachability(
            destination, CampaignReachabilityStatus.REACHABLE_NOW, route
        ),
    )
    assert resource_runtime._campaign_can_reach_now((24, 11)) is True
    interrupt(3, signature=("sig", 0))
    assert resource_runtime._campaign_can_reach_now((24, 11)) is False


def _block(to_map=ROUTE102):
    return ob.ObservedBlock(OLDALE, to_map, STEP, 3, ("sig", 0), ())


def _state(**facts):
    from modules.nuzlocke.campaign_state import FactStatus

    def fact(value):
        return SimpleNamespace(status=FactStatus.KNOWN, value=value)

    return SimpleNamespace(
        campaign_facts=SimpleNamespace(
            **{name: fact(value) for name, value in facts.items()}, capability=lambda name: fact(False)
        ),
        has_badge=lambda name: fact(False),
    )


def test_a_learned_block_is_explained_by_the_reviewed_requirement_for_the_map_it_leads_into():
    from modules.nuzlocke.campaign_access import CampaignAccessRequirement

    requirement = CampaignAccessRequirement(
        "route102:oldale_adventure_started",
        ROUTE102,
        required_facts=("pokedex_received",),
        description="Oldale's westward exit requires the Pokédex handoff",
        provenance=(
            ("producer_actions", "setflag:GivePokedex"),
            ("completion_evidence", "pokedex_received"),
            ("source", "data/maps/OldaleTown/scripts.inc:8#OldaleTown_OnTransition"),
        ),
    )
    explanation = ob.explain_block(_block(), _state(pokedex_received=False), [requirement])
    assert explanation.requirement_id == "route102:oldale_adventure_started"
    assert explanation.unmet_facts and "pokedex_received" in explanation.unmet_facts[0]
    assert (
        explanation.producer_actions == "setflag:GivePokedex" and explanation.completion_evidence == "pokedex_received"
    )
    text = ob.describe_block(_block(), explanation)
    assert "explained by route102:oldale_adventure_started" in text and "GivePokedex" in text


def test_the_real_oldale_requirement_explains_a_block_into_route_102():
    explanation = ob.explain_block(_block(), _state(pokedex_received=False))
    assert explanation is not None
    assert explanation.requirement_id == "route102:oldale_adventure_started"
    assert explanation.completion_evidence == "pokedex_received"
    assert "GivePokedex" in (explanation.producer_actions or "")
    assert explanation.unmet_facts
    # Once the fact is known true there is nothing unmet.
    assert ob.explain_block(_block(), _state(pokedex_received=True)).unmet_facts == ()


def test_a_block_no_reviewed_requirement_covers_is_reported_as_unexplained():
    assert ob.explain_block(_block(to_map=(99, 99)), _state(), []) is None
    assert "unexplained" in ob.describe_block(_block(to_map=(99, 99)), None)


def test_an_unavailable_campaign_state_prints_unknown_not_none():
    explanation = ob.explain_block(_block(), None)
    assert explanation is not None and explanation.evaluated is False
    text = ob.describe_block(_block(), explanation)
    assert "unmet=unknown (campaign state unavailable)" in text and "unmet=none" not in text
    evaluated = ob.describe_block(_block(), ob.explain_block(_block(), _state(pokedex_received=True)))
    assert "unmet=none" in evaluated
