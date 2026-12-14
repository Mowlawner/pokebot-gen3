import unittest
from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_readiness import BattleReadinessStatus
from modules.nuzlocke.trainer_preparation import (
    TrainerSource,
    build_exp_budget,
    projected_trainer_experience,
    select_trainer_source,
)


class TrainerPreparationTests(unittest.TestCase):
    def setUp(self):
        growth = SimpleNamespace(get_experience_needed_for_level=lambda level: 1000)
        self.party = (
            SimpleNamespace(
                is_egg=False,
                current_hp=20,
                total_hp=20,
                level=4,
                total_exp=100,
                species=SimpleNamespace(level_up_type=growth),
            ),
        )
        self.checkpoint = SimpleNamespace(
            party=(SimpleNamespace(species="Poochyena", level=5),),
        )

    def test_projected_trainer_exp_uses_species_yield_and_multiplier(self):
        species = SimpleNamespace(base_experience_yield=50)
        with patch("modules.nuzlocke.trainer_preparation.get_species_by_name", return_value=species):
            self.assertEqual(projected_trainer_experience(self.checkpoint), 52)

    def test_select_prefers_higher_safe_win_probability(self):
        less_safe = SimpleNamespace(
            status=BattleReadinessStatus.READY,
            win_probability=0.8,
            catastrophic_probability=0.05,
        )
        safer = SimpleNamespace(
            status=BattleReadinessStatus.READY,
            win_probability=0.9,
            catastrophic_probability=0.02,
        )
        sources = (
            TrainerSource("near", self.checkpoint, distance=1, route_simplification=100),
            TrainerSource("safe", self.checkpoint, distance=20, route_simplification=0),
        )
        with patch(
            "modules.nuzlocke.trainer_preparation.get_species_by_name",
            return_value=SimpleNamespace(base_experience_yield=50),
        ), patch(
            "modules.nuzlocke.trainer_preparation.assess_live_trainer_checkpoint",
            side_effect=(less_safe, safer),
        ):
            selected, evaluations = select_trainer_source(sources, self.party, level_cap=5)

        self.assertEqual(selected.source.trainer_id, "safe")
        self.assertEqual(len(evaluations), 2)

    def test_exp_budget_tracks_unavoidable_reward_and_remaining_deficit(self):
        with patch(
            "modules.nuzlocke.trainer_preparation.get_species_by_name",
            return_value=SimpleNamespace(base_experience_yield=50),
        ):
            budget = build_exp_budget(
                self.party,
                target_level=5,
                level_cap=5,
                unavoidable_checkpoints=(self.checkpoint,),
            )

        self.assertEqual(budget.unavoidable_exp, 52)
        self.assertEqual(budget.required_exp, 900)
        self.assertEqual(budget.remaining_deficit, 848)
        self.assertTrue(budget.mandatory_exp_is_legal)

    def test_rejects_reward_that_cannot_fit_below_hard_cap(self):
        ready = SimpleNamespace(
            status=BattleReadinessStatus.READY,
            win_probability=1.0,
            catastrophic_probability=0.0,
        )
        source = TrainerSource("too_much", self.checkpoint)
        with patch(
            "modules.nuzlocke.trainer_preparation.get_species_by_name",
            return_value=SimpleNamespace(base_experience_yield=1000),
        ), patch(
            "modules.nuzlocke.trainer_preparation.assess_live_trainer_checkpoint",
            return_value=ready,
        ):
            selected, evaluations = select_trainer_source((source,), self.party, level_cap=5)

        self.assertIsNone(selected)
        self.assertEqual(evaluations[0].cap_safe, False)
        self.assertIn("absorb", evaluations[0].rejection_reason)

    def test_a_member_with_no_damaging_move_does_not_count_as_room_for_the_experience(self):
        from modules.nuzlocke.trainer_preparation import _cap_assignment

        def member(power, headroom_level):
            growth = SimpleNamespace(
                get_experience_needed_for_level=lambda level: {15: 3375, 16: 4096}.get(level, 1000)
            )
            moves = (SimpleNamespace(move=SimpleNamespace(base_power=power)),)
            return SimpleNamespace(
                is_egg=False,
                current_hp=30,
                total_hp=30,
                level=headroom_level,
                total_exp=3300 if headroom_level == 15 else 100,
                species=SimpleNamespace(level_up_type=growth),
                moves=moves,
            )

        seedot_like = member(0, 11)  # Bide, Growth, Harden: all room, no attacks
        attacker_at_cap = member(40, 15)
        with patch(
            "modules.nuzlocke.trainer_preparation.experience_remaining_in_cap",
            side_effect=lambda pokemon, cap: 3000 if pokemon is seedot_like else 40,
        ):
            _recipient, _headroom, safe = _cap_assignment((seedot_like, attacker_at_cap), 200, 15)
            assert safe is False
            _recipient, _headroom, safe = _cap_assignment((seedot_like, attacker_at_cap), 30, 15)
            assert safe is True

    def test_bide_and_nature_power_count_as_attacks(self):
        from modules.nuzlocke.trainer_preparation import _can_attack

        def with_moves(*moves):
            return SimpleNamespace(moves=tuple(SimpleNamespace(move=move) for move in moves))

        bide = SimpleNamespace(base_power=1, effect="BIDE")
        nature_power = SimpleNamespace(base_power=0, effect="NATURE_POWER")
        growth = SimpleNamespace(base_power=0, effect="ATTACK_UP")
        assert _can_attack(with_moves(growth, bide))
        assert _can_attack(with_moves(growth, nature_power))
        assert not _can_attack(with_moves(growth))


if __name__ == "__main__":
    unittest.main()


def test_trainer_sources_share_a_total_time_budget_and_a_skipped_source_is_unselectable():
    from unittest.mock import patch

    from modules.nuzlocke import trainer_preparation as tp

    calls = []

    def fake_evaluate(source, party, **kwargs):
        calls.append((source.trainer_id, kwargs.get("time_budget_seconds")))
        clock[0] += 10.0
        return tp.TrainerSourceEvaluation(source, None, 100, None, None, True, 100, rejection_reason="not proven")

    clock = [0.0]
    sources = tuple(tp.TrainerSource(f"t{index}", object()) for index in range(5))
    with patch.object(tp, "evaluate_trainer_source", fake_evaluate), patch.object(
        tp.time, "monotonic", lambda: clock[0]
    ):
        selected, evaluations = tp.select_trainer_source(sources, (), per_source_seconds=6.0, total_seconds=25.0)
    # Budgets: 6 s, 6 s, then the 5 s that remain; the last two sources are never evaluated.
    assert [budget for _, budget in calls] == [6.0, 6.0, 5.0]
    assert [item.rejection_reason for item in evaluations[3:]] == [
        "evaluation skipped: preparation time budget exhausted"
    ] * 2
    assert selected is None
