"""A member at its target level can still assist while it has experience room inside the level (owner's bench policy, 2026-11-19)."""

from types import SimpleNamespace

import pytest

from modules.battle_capture_planner import choose_training_rotation
from modules.battle_planner import PlannerMove, PlannerOpponentMove, PlannerSwitch
from modules.nuzlocke.training_schedule import (
    MIN_EXP_ROOM_TO_PARTICIPATE,
    TrainRoute,
    choose_assignment,
    exp_room_at_target,
    may_participate,
    simulate,
)
from modules.nuzlocke.training_targets import blocked_party_indices
from tests.test_battle_capture_planner import capture_context

MAP = "route"


def exp_to_reach(name, level):
    return level**3


def needed(level):  # Medium-Fast: n^3
    return level**3


def member(name, level, progress, species=None):
    species = species or SimpleNamespace(level_up_type=SimpleNamespace(get_experience_needed_for_level=needed))
    return SimpleNamespace(
        name=name, level=level, total_exp=needed(level) + progress, species=species, current_hp=20, is_egg=False
    )


def test_the_room_is_what_lies_between_the_members_experience_and_the_next_level():
    starter = member("S", 8, progress=10)  # 512 + 10; Lv9 starts at 729
    assert exp_room_at_target(starter, 8) == needed(9) - 1 - (needed(8) + 10)
    assert exp_room_at_target(SimpleNamespace(), 8) is None  # unknown progress: no claim


def test_a_member_at_its_target_may_take_part_only_with_room_below_the_next_level():
    assert may_participate(7, 8) and may_participate(8, None)
    assert not may_participate(8, 8) and not may_participate(8, 8, None)
    assert not may_participate(8, 8, MIN_EXP_ROOM_TO_PARTICIPATE - 1)
    assert may_participate(8, 8, MIN_EXP_ROOM_TO_PARTICIPATE)
    assert not may_participate(9, 8, 500)  # above its target it is out whatever the room


def test_blocking_uses_the_room_not_just_the_level():
    roomy = member("A", 8, progress=10)
    nearly_there = member("B", 8, progress=needed(9) - needed(8) - 5)  # 4 points left
    over = member("C", 9, progress=0)
    party = [roomy, nearly_there, over]
    targets = {"A": 8, "B": 8, "C": 8}
    assert blocked_party_indices(party, targets, identity_of=lambda p: p.name) == (1, 2)


def routes(partner_name):
    def at(name, levels):
        if name == partner_name:
            return []
        return [TrainRoute(MAP, False, (partner_name,), 20.0, chain=())]

    return at


def test_a_partner_at_its_target_assists_while_its_room_lasts_and_never_levels():
    levels = {"Starter": 8, "Weak": 3}
    targets = {"Starter": 8, "Weak": 5}
    start_exp = {"Starter": needed(8) + 10, "Weak": needed(3)}
    without = simulate(levels, targets, routes("Starter"), exp_to_reach)
    assert not without.reached and without.no_route is not None  # by levels alone the starter has no headroom
    with_room = simulate(levels, targets, routes("Starter"), exp_to_reach, start_exp=start_exp)
    assert with_room.reached and with_room.exceeded == []
    assert with_room.levels["Starter"] == 8 and with_room.levels["Weak"] == 5


def test_when_the_room_runs_out_the_assist_stops_instead_of_overleveling():
    levels = {"Starter": 8, "Weak": 3}
    targets = {"Starter": 8, "Weak": 8}  # far more than 217 points of room can fund at half shares
    start_exp = {"Starter": needed(8) + 10, "Weak": needed(3)}
    outcome = simulate(levels, targets, routes("Starter"), exp_to_reach, start_exp=start_exp)
    assert not outcome.reached and outcome.exceeded == [] and outcome.levels["Starter"] == 8


def test_a_chain_dilutes_the_starters_share_and_reaches_a_larger_bench_with_the_same_room():
    levels = {"Starter": 8, "A": 3, "B": 3, "C": 3}
    targets = {"Starter": 8, "A": 4, "B": 4, "C": 4}
    start_exp = {"Starter": needed(8) + 10, "A": needed(3), "B": needed(3), "C": needed(3)}

    def at(chain):
        def inner(name, current):
            if name == "Starter":
                return []
            return [TrainRoute(MAP, False, ("Starter",), 24.0, chain=chain)]

        return inner

    lone = simulate(levels, targets, at(()), exp_to_reach, start_exp=start_exp)
    chained = simulate(levels, targets, at(("A", "B", "C")), exp_to_reach, start_exp=start_exp)
    assert chained.reached and chained.exceeded == []
    assert chained.fights < lone.fights or not lone.reached  # three members share each fight instead of one at a time


def test_the_first_assignment_uses_the_room_when_it_is_given():
    levels = {"Starter": 8, "Weak": 3}
    targets = {"Starter": 8, "Weak": 5}
    route = lambda name: [TrainRoute(MAP, False, ("Starter",), 20.0)] if name == "Weak" else []
    assert not hasattr(choose_assignment(levels, targets, route), "partner")  # NoRoute
    chosen = choose_assignment(levels, targets, route, room=lambda name: 90.0)
    assert chosen.partner == "Starter" and not chosen.independent


# --- the runtime: the finisher and the chain only use a member whose room covers its share of this fight --------------------


def fight(*switches, reward=40, participants=(0,)):
    return capture_context(
        active_name="Wingull",
        active_party_index=0,
        active_hp=13,
        active_max_hp=13,
        opponent_name="Wurmple",
        opponent_hp=17,
        opponent_max_hp=17,
        moves=(PlannerMove(0, "Growl", 0, 0, effect="ATTACK_DOWN"),),
        switches=switches,
        opponent_moves=(PlannerOpponentMove("Tackle", 2, 3, accuracy=1.0, critical_damage_max=6),),
        items=(),
        is_wild=True,
        capture_target=False,
        capture_available=False,
        battle_objective="training",
        can_run=True,
        can_switch=True,
        opponent_response_facts_complete=True,
        campaign_owned=True,
        experience_reward=reward,
        experience_participants=participants,
    )


def starter(room):
    return PlannerSwitch(
        1, "Starter", 30, 30, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),), level=8, exp_room=room
    )


def test_a_starter_at_its_target_finishes_only_while_its_room_covers_its_share():
    # reward 40, participants so far {lead} + the finisher = 2 -> the finisher's share is 20
    assert choose_training_rotation(fight(starter(room=25))).party_index == 1
    assert choose_training_rotation(fight(starter(room=19))) is None  # it would be pushed over its target
    assert choose_training_rotation(fight(starter(room=None))).party_index == 1  # no plan: no restriction


def test_a_chain_dilutes_the_share_so_the_same_room_that_blocked_a_pair_now_covers_it():
    helper = lambda index: PlannerSwitch(
        index, f"Bench{index}", 15, 15, 3, moves=(PlannerMove(0, "Growl", 0, 0, effect="ATTACK_DOWN"),), level=3
    )
    # room 12 cannot cover a two-way share of 40 (20) ... but with the lead and two chain members already in, the starter's share is 40 / 4 = 10
    assert choose_training_rotation(fight(starter(room=12))) is None
    packed = fight(starter(room=12), helper(2), participants=(0, 2, 3))
    assert choose_training_rotation(packed).party_index == 1 and not choose_training_rotation(packed).chain


# --- the plan, end to end: run 13's party with real species, tables and experience progress ------------------------------------


def test_the_bench_is_raised_through_a_starter_that_never_levels(monkeypatch):
    from modules.nuzlocke import capture_coverage
    from modules.nuzlocke.training_plan_runtime import plan_capture_training
    from tests.test_training_independence import (
        ROUTE_102_ROWS,
        ROUTE_104_ROWS,
        WOODS_ROWS,
        _neutral_stats,
        full_table,
        mon,
    )

    def at_level(m, level):
        stats = _neutral_stats(m.species, level)
        return SimpleNamespace(
            species=m.species,
            level=level,
            stats=stats,
            nickname=m.nickname,
            total_hp=stats.hp,
            current_hp=stats.hp,
            ability=None,
            moves=m.moves,
        )

    monkeypatch.setattr(capture_coverage, "_member_at_level", at_level)

    def live(name, level, moves, progress=10):
        pokemon = SimpleNamespace(is_egg=False, **vars(mon(name, level, moves)))
        pokemon.total_exp = pokemon.species.level_up_type.get_experience_needed_for_level(level) + progress
        return pokemon

    party = [
        live("Mudkip", 8, ("Tackle", "Growl", "Mud-slap")),
        live("Zigzagoon", 3, ("Tackle", "Growl")),
        live("Poochyena", 4, ("Tackle",)),
        live("Wingull", 2, ("Growl", "Water Gun")),
    ]
    maps = [((0, 17), full_table(ROUTE_102_ROWS)), ((0, 19), full_table(ROUTE_104_ROWS))]
    outcome = plan_capture_training(
        party,
        full_table(WOODS_ROWS),
        trainer_level=9,
        level_cap=15,
        required=0.8,
        boss_types=(),
        train_maps=maps,
        member_at_level=at_level,
    )
    raised = {name: after for name, _before, after in outcome.reserve.raised}
    assert raised.get("Wingull", 0) >= 4 and raised.get("Zigzagoon", 0) >= 4  # the bench rose
    assert outcome.plan.target_of("Mudkip") == 8 and outcome.carried_out  # and the starter was never asked to level
    # the same party without experience progress falls back to whole levels: no headroom, no assist, nobody raised
    for member in party:
        del member.total_exp
    flat = plan_capture_training(
        party,
        full_table(WOODS_ROWS),
        trainer_level=9,
        level_cap=15,
        required=0.8,
        boss_types=(),
        train_maps=maps,
        member_at_level=at_level,
    )
    assert not flat.reserve.raised


def test_run_14s_party_puts_a_bench_member_in_front_so_the_chain_can_start(monkeypatch):
    """The starter used to lead and finish everything: nobody could train alone, so nobody was planned to lead (supervised run 14)."""

    from modules.nuzlocke import resource_runtime as rr
    from modules.context import context
    from tests.test_training_independence import ROUTE_102_ROWS, _neutral_stats, full_table, mon as real_mon

    def live(name, level, moves, progress=10):
        pokemon = SimpleNamespace(is_egg=False, **vars(real_mon(name, level, moves)))
        pokemon.total_exp = pokemon.species.level_up_type.get_experience_needed_for_level(level) + progress
        return pokemon

    party = [
        live("Mudkip", 8, ("Tackle", "Growl", "Mud-slap")),
        live("Zigzagoon", 3, ("Tackle", "Growl")),
        live("Wingull", 2, ("Growl", "Water Gun")),
    ]
    ids = {id(member): member.nickname for member in party}
    monkeypatch.setattr(rr, "get_party", lambda: party)
    monkeypatch.setattr(rr, "get_player_location", lambda: ((0, 17), (1, 1)))
    monkeypatch.setattr(
        "modules.nuzlocke.wild_threat.land_encounters_for_map", lambda map_id: full_table(ROUTE_102_ROWS)
    )
    monkeypatch.setattr(rr.PokemonIdentity, "from_pokemon", staticmethod(lambda pokemon: ids[id(pokemon)]))
    monkeypatch.setattr(
        context, "campaign_training_targets", {"Mudkip": 8, "Zigzagoon": 6, "Wingull": 6}, raising=False
    )
    assert rr._planned_trainee_index() == 2  # Wingull (deficit 4) leads; Mudkip finishes from its room inside Lv8
    # without room the starter cannot finish, so nobody leads (the old, safe behavior)
    del party[0].total_exp
    assert rr._planned_trainee_index() is None
