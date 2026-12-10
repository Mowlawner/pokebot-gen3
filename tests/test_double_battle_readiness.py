"""A double battle is ready only when the joint planner keeps both slots alive against the opening foes (owner: do not enter a battle the bot
expects to lose). Live run 45 entered Gina and Mia on solo-line readiness and ended in Manual mode.
"""

from dataclasses import replace
from types import SimpleNamespace

from modules.battle_readiness import BattleReadiness, BattleReadinessStatus
from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_readiness import (
    TrainerReadinessMember,
    _neutral_stats,
    best_opening_pair,
    with_double_battle_check,
)

GINA_AND_MIA = SimpleNamespace(
    checkpoint_id="rom:BPEE0:483",
    party=(
        SimpleNamespace(species="Seedot", level=6, moves=("Bide", "Harden")),
        SimpleNamespace(species="Lotad", level=6, moves=("Astonish", "Growl")),
    ),
)


def member(index, species, level, hp, moves, max_hp=None):
    sp = get_species_by_name(species)
    neutral = _neutral_stats(sp, level)
    stats = SimpleNamespace(
        **{k: getattr(neutral, k) for k in ("hp", "attack", "defence", "speed", "special_attack", "special_defence")}
    )
    learned = tuple(SimpleNamespace(move=get_move_by_name(m), pp=get_move_by_name(m).pp) for m in moves)
    return TrainerReadinessMember(index, species, species, level, hp, max_hp or hp, stats.speed, learned, stats)


def ready(lead=0, partner=1, ratio=0.9):
    return BattleReadiness(
        "rom:BPEE0:483",
        BattleReadinessStatus.READY,
        0.99,
        0.01,
        required_hp_ratio=ratio,
        reason="solo lines ready",
        lead_party_index=lead,
        lead_name="x",
        double_battle=True,
        partner_party_index=partner,
    )


STRONG = (
    member(0, "Poochyena", 4, 17, ("Tackle",)),
    member(1, "Torchic", 9, 27, ("Scratch", "Ember")),
    member(2, "Shroomish", 9, 32, ("Tackle", "Absorb")),
)


def test_the_best_healthy_pair_becomes_the_lead_and_partner():
    result = with_double_battle_check(ready(lead=0, partner=1), GINA_AND_MIA, STRONG)
    assert result.status is BattleReadinessStatus.READY
    assert {result.lead_party_index, result.partner_party_index} == {1, 2}  # not the L4 Poochyena
    assert "joint double-battle planner keeps both slots alive" in result.reason


def test_a_party_the_joint_planner_expects_to_lose_a_slot_to_is_prepare_not_ready():
    weak = (member(0, "Poochyena", 3, 6, ("Tackle",)), member(1, "Wurmple", 3, 6, ("Tackle",)))
    plan = best_opening_pair(GINA_AND_MIA, weak, 0.0)
    assert plan is not None and not plan[2].ok
    result = with_double_battle_check(ready(ratio=0.0), GINA_AND_MIA, weak)
    assert result.status is BattleReadinessStatus.PREPARE
    assert "no opening pair keeps every slot alive" in result.reason and "Seedot L6" in result.reason


def test_a_hurt_party_below_the_hp_ratio_cannot_field_a_pair_and_needs_healing():
    hurt = tuple(replace(m, current_hp=2) for m in STRONG)  # 2 HP of 17-32 is under the 0.9 ratio
    result = with_double_battle_check(ready(ratio=0.9), GINA_AND_MIA, hurt)
    assert result.status is BattleReadinessStatus.PREPARE  # healing fixes it: a need, not an unknown
    assert "fewer than two members are healthy enough" in result.reason


def test_a_foe_whose_moves_are_unknown_is_unknown_never_ready():
    unknown = SimpleNamespace(checkpoint_id="rom:x", party=(SimpleNamespace(species="Seedot", level=6, moves=()),))
    assert with_double_battle_check(ready(), unknown, STRONG).status is BattleReadinessStatus.UNKNOWN


def test_single_battles_and_results_that_are_not_ready_are_left_alone():
    single = replace(ready(), double_battle=False)
    assert with_double_battle_check(single, GINA_AND_MIA, STRONG) == single
    prepare = replace(ready(), status=BattleReadinessStatus.PREPARE)
    assert with_double_battle_check(prepare, GINA_AND_MIA, STRONG) == prepare
    unknown_kind = replace(ready(), double_battle=None)
    assert with_double_battle_check(unknown_kind, GINA_AND_MIA, STRONG) == unknown_kind


def test_a_double_battle_needs_a_near_full_party_even_when_the_single_battle_bar_is_lower():
    """Run 45's pair: Torchic at 16 of 27 HP passes the single-battle 0.5 ratio and is not near full."""

    torchic = replace(member(0, "Torchic", 9, 27, ("Scratch", "Ember")), current_hp=16)
    wurmple = member(1, "Wurmple", 5, 19, ("Tackle",))
    result = with_double_battle_check(ready(ratio=0.5), GINA_AND_MIA, (torchic, wurmple))
    assert result.status is BattleReadinessStatus.PREPARE
    assert "fewer than two members are healthy enough" in result.reason
