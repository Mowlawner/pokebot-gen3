"""Participating earns the experience; a member that already took part gains nothing by switching in again.

Supervised run 7 rotated Taillow, Wingull and Torchic for about 17 turns against a 3 HP Wurmple: the search rewarded handing the
knockout to a high-value member, and it forgot at every turn that a member had already taken part (owner, 2026-11-18).
"""

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_strategies import nuzlocke_level_balancing as nlb
from modules.context import context

Strategy = nlb.NuzlockeLevelBalancingBattleStrategy


def test_the_participant_mask_names_the_party_slots_whose_bit_is_set():
    assert Strategy._participants_from_mask(0b000101) == (0, 2)
    assert Strategy._participants_from_mask(0) == ()
    assert Strategy._participants_from_mask(0b111111) == (0, 1, 2, 3, 4, 5)
    assert Strategy._participants_from_mask(0b1000000) == ()  # only the six party slots exist


def test_the_live_reader_uses_the_games_own_mask_for_the_players_side_and_never_raises():
    with patch("modules.memory.read_symbol", lambda symbol, offset, size: bytes([0b0110])) as reader:
        assert Strategy._read_sent_pokes_to_opponent() == (1, 2)

    seen = []

    def spy(symbol, offset, size):
        seen.append((symbol, offset, size))
        return bytes([1])

    with patch("modules.memory.read_symbol", spy):
        Strategy._read_sent_pokes_to_opponent()
    assert seen == [("gSentPokesToOpponent", 0, 1)]

    def broken(symbol, offset, size):
        raise RuntimeError("unreadable")

    with patch("modules.memory.read_symbol", broken):
        assert Strategy._read_sent_pokes_to_opponent() == ()


def test_the_published_facts_include_the_participants_so_the_search_remembers_them():
    party = [SimpleNamespace(is_egg=False, current_hp=10), SimpleNamespace(is_egg=False, current_hp=10)]
    previous = getattr(context, "battle_experience_participants", ())
    try:
        with (
            patch.object(nlb, "get_party", lambda: party),
            patch.object(nlb, "_encounter_experience_reward", lambda battle_state, opponent=None: 40),
            patch.object(nlb, "_active_level_cap", lambda: 15),
            patch.object(nlb, "_experience_headroom", lambda index, cap: 100),
            patch.object(Strategy, "_read_sent_pokes_to_opponent", staticmethod(lambda: (0, 1))),
        ):
            Strategy._publish_expectiminimax_experience_facts(SimpleNamespace())
        assert context.battle_experience_participants == (0, 1)
        assert context.battle_experience_reward == 40
    finally:
        context.battle_experience_participants = previous


def test_the_planner_context_exposes_the_recorded_participants():
    from modules.battle_planner import PlannerContext

    assert PlannerContext.__dataclass_fields__["experience_participants"].default == ()


def test_a_member_at_its_planned_target_is_published_with_no_usable_experience():
    party = [SimpleNamespace(is_egg=False, current_hp=10), SimpleNamespace(is_egg=False, current_hp=10)]
    previous = getattr(context, "battle_experience_values", ())
    try:
        with (
            patch.object(nlb, "get_party", lambda: party),
            patch.object(nlb, "_encounter_experience_reward", lambda battle_state, opponent=None: 40),
            patch.object(nlb, "_active_level_cap", lambda: 15),
            patch.object(nlb, "_experience_headroom", lambda index, cap: 100),
            patch.object(nlb, "_training_target_blocks", lambda index: index == 0),
            patch.object(Strategy, "_read_sent_pokes_to_opponent", staticmethod(lambda: ())),
        ):
            Strategy._publish_expectiminimax_experience_facts(SimpleNamespace())
        assert dict(context.battle_experience_values) == {0: 0.0, 1: 100.0}
    finally:
        context.battle_experience_values = previous


def test_the_cap_legality_fact_covers_the_active_member_and_earlier_participants():
    """Run 70: a capped Torchic led a wild fight; the win's share would have passed the cap, whoever landed the last hit."""

    party = [SimpleNamespace(is_egg=False, current_hp=10), SimpleNamespace(is_egg=False, current_hp=10)]
    battle_state = SimpleNamespace(own_side=SimpleNamespace(active_battler=SimpleNamespace(party_index=1)))
    seen = []

    def legal(state, participants, opponent=None):
        seen.append(set(participants))
        return 0 not in participants  # slot 0 has no room under the cap

    previous = getattr(context, "battle_cap_illegal_win", False)
    try:
        with (
            patch.object(nlb, "get_party", lambda: party),
            patch.object(nlb, "_encounter_experience_reward", lambda battle_state, opponent=None: 40),
            patch.object(nlb, "_active_level_cap", lambda: 15),
            patch.object(nlb, "_experience_headroom", lambda index, cap: 100),
            patch.object(nlb, "_participants_remain_cap_legal", legal),
            patch.object(Strategy, "_read_sent_pokes_to_opponent", staticmethod(lambda: (0,))),
        ):
            Strategy._publish_expectiminimax_experience_facts(battle_state)
            assert (
                seen == [{0, 1}] and context.battle_cap_illegal_win is True
            )  # the earlier participant counts, not only the active one
            Strategy._publish_expectiminimax_experience_facts(battle_state, cap_applies=False)
            assert (
                context.battle_cap_illegal_win is False
            )  # while the boss that sets the cap is fought the cap no longer applies
    finally:
        context.battle_cap_illegal_win = previous
