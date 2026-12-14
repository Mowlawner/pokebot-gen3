import unittest

from types import SimpleNamespace

from modules.nuzlocke.campaign_state import CampaignFacts, Fact, FactStatus
from modules.nuzlocke.level_cap import (
    assess_level_cap,
    can_receive_experience_without_exceeding_cap,
    evaluate_battle_entry,
)
from modules.nuzlocke.rule_config import CampaignRulesConfig


def facts(first_badge=False, second_badge=False):
    values = [Fact.unavailable() for _ in range(15)]
    values[-1] = Fact.known(first_badge)
    return CampaignFacts(*values, second_badge_obtained=Fact.known(second_badge))


class LevelCapTests(unittest.TestCase):
    def test_roxanne_cap_rejects_over_cap_party_member(self):
        assessment = assess_level_cap(
            facts(), [SimpleNamespace(level=16, party_index=2)], objective_id="defeat_roxanne"
        )

        self.assertTrue(assessment.active_boss)
        self.assertEqual(assessment.level_cap, 15)
        self.assertEqual(assessment.illegal_party_indices, (2,))
        self.assertFalse(assessment.legal)

    def test_active_cap_applies_to_any_campaign_battle_entry(self):
        decision = evaluate_battle_entry(
            facts(),
            [SimpleNamespace(level=99)],
            objective_id="complete_rustboro_goods_stolen",
        )

        # A member above the cap is benched, not a violation (owner, 2026-11-30): entry is allowed and the member is named.
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.benched_party_indices, (0,))
        self.assertIn("benched", decision.reason)
        self.assertEqual(decision.assessment.status, FactStatus.KNOWN)

    def test_unknown_completion_is_conservative(self):
        values = [Fact.unavailable() for _ in range(15)]
        decision = evaluate_battle_entry(
            CampaignFacts(*values), [SimpleNamespace(level=1)], objective_id="defeat_roxanne"
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.assessment.status, FactStatus.UNAVAILABLE)

    def test_defeated_roxanne_advances_to_brawlys_cap(self):
        assessment = assess_level_cap(
            facts(True), [SimpleNamespace(level=16, party_index=0)], objective_id="defeat_brawly"
        )

        self.assertEqual(assessment.active_boss.boss_id, "brawly")
        self.assertEqual(assessment.level_cap, 19)
        self.assertTrue(assessment.legal)

    def test_both_badges_advance_past_implemented_cap(self):
        decision = evaluate_battle_entry(facts(True, True), [SimpleNamespace(level=99)], objective_id="defeat_brawly")

        self.assertTrue(decision.allowed)
        self.assertIsNone(decision.assessment.active_boss)

    def test_disabled_level_cap_allows_over_cap_party(self):
        decision = evaluate_battle_entry(
            facts(),
            [SimpleNamespace(level=99)],
            objective_id="defeat_roxanne",
            rule_config=CampaignRulesConfig.unrestricted(),
        )

        self.assertTrue(decision.allowed)

    def test_projected_experience_must_remain_below_the_next_cap_level(self):
        growth = SimpleNamespace(get_experience_needed_for_level=lambda level: {15: 3000, 16: 4000}[level])
        pokemon = SimpleNamespace(
            level=14,
            total_exp=3900,
            species=SimpleNamespace(level_up_type=growth),
        )

        self.assertTrue(can_receive_experience_without_exceeding_cap(pokemon, 50, 15))
        self.assertFalse(can_receive_experience_without_exceeding_cap(pokemon, 100, 15))


if __name__ == "__main__":
    unittest.main()
