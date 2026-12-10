"""Poison: the Potion bridge is a last resort, and the Antidote reserve follows what the road ahead can do (owner policy, 2026-11-20)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from modules.nuzlocke.poison_exposure import poisoning_species, species_can_poison
from modules.nuzlocke.resource_policy import (
    HealingResource,
    PartyResource,
    RecoverySupplyPolicy,
    ResourceSnapshot,
    poison_bridge,
)
from modules.pokemon import get_species_by_name

POTION = HealingResource("Potion", 3, 20)
SUPER_POTION = HealingResource("Super Potion", 1, 50)
MAX_POTION = HealingResource("Max Potion", 1, 255)
ANTIDOTE = HealingResource("Antidote", 2, 0)


def snap(*members, items=(POTION,)):
    return ResourceSnapshot(party=tuple(members), bag_healing_items=tuple(items))


def member(hp, max_hp=40, status="poisoned"):
    return PartyResource(current_hp=hp, max_hp=max_hp, status=status, fainted=hp <= 0)


class TestPoisonBridge:
    def test_one_hp_left_is_the_moment_to_bridge(self):
        bridge = poison_bridge(snap(member(1)))
        assert bridge.party_index == 0 and bridge.item.name == "Potion"

    def test_a_member_that_can_take_another_step_walks_on(self):
        assert poison_bridge(snap(member(2, max_hp=21))) is None  # not at 1 HP, and a Potion would waste 1 HP

    def test_full_potion_benefit_is_the_other_moment(self):
        assert poison_bridge(snap(member(20))).item.name == "Potion"  # missing exactly 20
        assert poison_bridge(snap(member(21))) is None  # a Potion would waste 1 HP

    def test_a_cure_item_in_the_bag_means_no_bridge(self):
        assert poison_bridge(snap(member(1), items=(POTION, ANTIDOTE))) is None

    def test_badly_poisoned_counts(self):
        assert poison_bridge(snap(member(1, status="badly poisoned"))) is not None

    def test_unpoisoned_and_fainted_members_are_never_targets(self):
        assert poison_bridge(snap(member(1, status="none"))) is None
        assert poison_bridge(snap(member(0))) is None

    def test_the_target_is_the_poisoned_slot_not_the_first_slot(self):
        bridge = poison_bridge(snap(member(5, status="none"), member(1)))
        assert bridge.party_index == 1

    def test_the_weakest_poisoned_member_goes_first(self):
        assert poison_bridge(snap(member(15), member(1))).party_index == 1

    def test_the_smallest_sufficient_item_is_spent(self):
        assert poison_bridge(snap(member(1), items=(SUPER_POTION, POTION))).item.name == "Potion"
        # Missing 39 HP: a Potion (20) is fully used, a Super Potion (50) would not be, so the Potion goes first.
        assert poison_bridge(snap(member(1), items=(SUPER_POTION,))).item.name == "Super Potion"

    def test_a_full_heal_item_is_spent_only_at_one_hp(self):
        assert poison_bridge(snap(member(5), items=(MAX_POTION,))) is None
        assert poison_bridge(snap(member(1), items=(MAX_POTION,))).item.name == "Max Potion"

    def test_no_hp_item_no_bridge(self):
        assert poison_bridge(snap(member(1), items=())) is None


class TestPoisonExposure:
    @pytest.mark.parametrize(
        ("name", "level", "expected"),
        [
            ("Wurmple", 6, True),  # Poison Sting at 5
            ("Shroomish", 6, True),  # Effect Spore
            ("Taillow", 6, False),
            ("Zigzagoon", 5, False),
            ("Poochyena", 5, False),
            ("Oddish", 13, False),  # Poisonpowder arrives at 14
            ("Oddish", 14, True),
        ],
    )
    def test_species_are_judged_from_learnset_and_ability(self, name, level, expected):
        assert species_can_poison(get_species_by_name(name), level) is expected

    def test_exposure_lists_only_species_that_can_poison_and_skips_unreadable_ones(self):
        threats = [
            SimpleNamespace(species=get_species_by_name("Wurmple"), max_level=6),
            SimpleNamespace(species=get_species_by_name("Taillow"), max_level=6),
            SimpleNamespace(species=None, max_level=6),
        ]
        assert poisoning_species(threats) == ("Wurmple",)
        assert poisoning_species([]) == ()


class TestAntidoteReserveFollowsExposure:
    policy = RecoverySupplyPolicy()

    def test_without_exposure_the_lower_threshold_decides(self):
        assert not self.policy.needs_restock(2, 5)
        assert self.policy.needs_restock(1, 5)

    def test_with_exposure_antidotes_are_topped_up_to_target(self):
        assert self.policy.needs_restock(3, 5, poison_exposed=True)
        assert not self.policy.needs_restock(4, 5, poison_exposed=True)

    def test_exposure_does_not_touch_the_potion_floor(self):
        assert not self.policy.needs_restock(4, 2, poison_exposed=True)
        assert self.policy.needs_restock(4, 1, poison_exposed=True)


class TestPoisonExposedAhead:
    def run(self, species_names, *, corridor_cost=10):
        from modules.nuzlocke import campaign_objectives as co

        co._poison_exposure_cache.clear()
        co._last_poison_exposure = False
        threats = [SimpleNamespace(species=get_species_by_name(n), max_level=6) for n in species_names]
        objective = SimpleNamespace(completion=SimpleNamespace(evaluate=lambda state: co.Fact.known(False)))
        with (
            patch("modules.player.get_player_avatar", return_value=SimpleNamespace(map_group_and_number=(0, 1))),
            patch("modules.nuzlocke.field_lead._route_corridor", return_value=(((0, 1), (0, 2)), corridor_cost)),
            patch("modules.nuzlocke.field_lead._threats_for_maps", return_value=tuple(threats)),
            patch("modules.nuzlocke.field_lead.objective_map", return_value=(0, 2)),
            patch.object(co, "initial_emerald_campaign", return_value=(objective,)),
            patch.object(co, "campaign_encounter_methods", return_value=frozenset()),
            patch.object(co, "get_world_map_graph", return_value=MagicMock()),
        ):
            return co.poison_exposed_ahead(MagicMock())

    def test_a_corridor_with_a_poisoner_is_exposed(self):
        assert self.run(["Taillow", "Wurmple"]) is True

    def test_a_corridor_without_one_is_not(self):
        assert self.run(["Taillow", "Zigzagoon"]) is False

    def test_an_unroutable_position_keeps_the_last_answer(self):
        from modules.nuzlocke import campaign_objectives as co

        assert self.run(["Wurmple"]) is True
        # Standing in a Mart interior: no corridor cost. The previous answer holds instead of reading "no corridor" as "safe".
        co._poison_exposure_cache.clear()
        with (
            patch("modules.player.get_player_avatar", return_value=SimpleNamespace(map_group_and_number=(9, 9))),
            patch("modules.nuzlocke.field_lead._route_corridor", return_value=(((9, 9),), None)),
            patch("modules.nuzlocke.field_lead.objective_map", return_value=(0, 2)),
            patch.object(
                co,
                "initial_emerald_campaign",
                return_value=(SimpleNamespace(completion=SimpleNamespace(evaluate=lambda s: co.Fact.known(False))),),
            ),
            patch.object(co, "campaign_encounter_methods", return_value=frozenset()),
            patch.object(co, "get_world_map_graph", return_value=MagicMock()),
        ):
            assert co.poison_exposed_ahead(MagicMock()) is True


class TestPoisonBridgeListener:
    def frame(self, **overrides):
        values = dict(frame_count=20, game_state=None, script_stack=[], controller_stack=[])
        values.update(overrides)
        return SimpleNamespace(**values)

    def make(self):
        from modules.memory import GameState
        from modules.modes._listeners import PoisonBridgeListener

        return PoisonBridgeListener(), GameState

    def test_only_opted_in_modes_in_a_quiet_overworld_start_a_bridge(self):
        listener, GameState = self.make()
        mode = SimpleNamespace(poison_bridge_enabled=True)
        poisoned = SimpleNamespace(
            is_valid=True,
            current_hp=1,
            status_condition=__import__("modules.pokemon", fromlist=["StatusCondition"]).StatusCondition.Poison,
        )
        stack = []
        with (
            patch("modules.modes._listeners.get_party", return_value=[poisoned]),
            patch("modules.modes._listeners.player_avatar_is_standing_still", return_value=True),
            patch("modules.modes._listeners.context", SimpleNamespace(controller_stack=stack)),
        ):
            listener.handle_frame(
                SimpleNamespace(poison_bridge_enabled=False), self.frame(game_state=GameState.OVERWORLD)
            )
            listener.handle_frame(mode, self.frame(game_state=GameState.BATTLE))
            listener.handle_frame(mode, self.frame(game_state=GameState.OVERWORLD, frame_count=21))
            listener.handle_frame(mode, self.frame(game_state=GameState.OVERWORLD, script_stack=["x"]))
            assert stack == []
            listener.handle_frame(mode, self.frame(game_state=GameState.OVERWORLD))
            assert len(stack) == 1
