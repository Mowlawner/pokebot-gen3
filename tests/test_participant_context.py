"""The per-fight participant limit the campaign search is given (``battle_planner._campaign_participant_limit``)."""

from types import SimpleNamespace

from modules.battle_planner import (
    PlannerMove,
    PlannerOpponentMove,
    PlannerSwitch,
    SearchConfig,
    _campaign_participant_limit,
    _scaled_campaign_config,
)


def foe_move(damage=(2, 3), accuracy=1.0, effect=None, secondary=0.0):
    return PlannerOpponentMove("Foe Hit", damage[0], damage[1], accuracy, effect=effect, secondary_chance=secondary)


def member(index, hp=30, damage=(2, 3), value_moves=((8, 10),), accuracy=1.0):
    moves = tuple(PlannerMove(i, f"M{i}", low, high, accuracy=accuracy) for i, (low, high) in enumerate(value_moves))
    return PlannerSwitch(
        index,
        f"Bench{index}",
        hp,
        hp,
        damage[1],
        moves=moves,
        incoming_moves=(("Foe Hit", damage[0], damage[1], damage[1] * 2),),
    )


def context(**changes):
    values = dict(
        experience_reward=100,
        experience_values=(
            (0, 50.0),
            (1, 5.0),
            (2, 50.0),
            (3, 50.0),
        ),  # slot 1 (the finisher) can use little of its share
        experience_participants=(0,),
        active_party_index=0,
        active_hp=30,
        opponent_hp=60,
        opponent_name="Foe",
        moves=(PlannerMove(0, "Poke", 1, 2),),
        opponent_moves=(foe_move(),),
        switches=(member(1, value_moves=((9, 11),)), member(2), member(3)),
    )
    values.update(changes)
    return SimpleNamespace(**values)


def test_no_experience_facts_or_no_usable_foe_move_changes_nothing():
    assert _campaign_participant_limit(context(experience_reward=0)) is None
    assert _campaign_participant_limit(context(experience_values=())) is None
    assert _campaign_participant_limit(context(opponent_moves=())) is None
    assert _campaign_participant_limit(context(opponent_moves=(PlannerOpponentMove("Bide", 0, 0),))) is None


def test_a_finisher_that_can_use_its_share_needs_no_chain():
    roomy = context(experience_values=((0, 50.0), (1, 500.0), (2, 50.0), (3, 50.0)))
    assert _campaign_participant_limit(roomy) == 2


def test_a_finisher_that_cannot_use_its_share_and_a_cheap_long_fight_grow_the_chain():
    assert _campaign_participant_limit(context()) > 2


def test_a_hard_hitting_foe_keeps_the_chain_at_two():
    heavy = context(
        opponent_hp=20,
        opponent_moves=(foe_move(damage=(20, 28)),),
        switches=(
            member(1, damage=(20, 28), value_moves=((9, 11),)),
            member(2, damage=(20, 28)),
            member(3, damage=(20, 28)),
        ),
    )
    assert _campaign_participant_limit(heavy) == 2


def test_a_member_that_can_use_none_of_the_share_never_joins():
    capped = context(experience_values=((0, 50.0), (1, 5.0), (2, 0.0), (3, 0.0)))
    assert _campaign_participant_limit(capped) == 2


def test_the_search_config_takes_the_derived_limit_and_an_explicit_one_wins():
    base = SearchConfig(experience_participant_limit=4)
    derived = _scaled_campaign_config(base, context(experience_participant_limit=None))
    assert 2 <= derived.experience_participant_limit <= 4
    fixed = _scaled_campaign_config(base, context(experience_participant_limit=3))
    assert fixed.experience_participant_limit == 3
    unchanged = _scaled_campaign_config(base, context(experience_reward=0, experience_participant_limit=None))
    assert unchanged.experience_participant_limit == 4
