"""Training must heal when the lead cannot survive the map's wild table."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import campaign_preparation_loop as loop_module
from modules.nuzlocke.wild_threat import assess_training_health, worst_wild_threat
from modules.pokemon import get_species_by_name
from modules.trainer_readiness import _trainer_battler


def table(*entries):
    return [
        SimpleNamespace(species=get_species_by_name(name), min_level=2, max_level=level)
        for name, level in entries
    ]


ROUTE_101 = table(("Wurmple", 3), ("Zigzagoon", 3), ("Poochyena", 3), ("Wingull", 3))


def torchic(hp: int | None = None, level: int = 5):
    battler = _trainer_battler("Torchic", level)
    total = battler.stats.hp
    return SimpleNamespace(
        species=battler.species,
        level=level,
        stats=battler.stats,
        ability=None,
        current_hp=total if hp is None else hp,
        total_hp=total,
    )


def test_threat_is_the_largest_hit_in_the_table_and_includes_criticals():
    threat = worst_wild_threat(torchic(), ROUTE_101)
    assert threat is not None
    assert threat.species == "Wingull" and threat.move == "Water Gun"  # super effective on Torchic
    assert threat.critical_max > threat.normal_max > 0


@pytest.mark.parametrize("hp,heal", [(19, False), (17, False), (16, True), (10, True), (5, True)])
def test_lone_torchic_heals_below_the_safe_floor_but_not_at_full_hp(hp, heal):
    assessment = assess_training_health(torchic(hp), ROUTE_101)
    assert assessment.needs_heal is heal
    assert assessment.viable_when_healed is True


def test_the_legacy_flat_percentage_would_have_let_it_train_at_5_hp():
    # 5/19 is 26%, above the default 20% hp_threshold: the legacy rule keeps
    # fighting. The new rule does not.
    assert 5 / 19 * 100 > 20
    assert assess_training_health(torchic(5), ROUTE_101).needs_heal is True


def test_healing_cannot_help_when_full_hp_is_below_the_floor():
    strong_table = table(("Wingull", 14), ("Zigzagoon", 14))
    assessment = assess_training_health(torchic(), strong_table)
    assert assessment.viable_when_healed is False
    assert "even at full HP" in assessment.reason


def test_an_empty_or_unknown_table_never_forces_a_heal():
    assessment = assess_training_health(torchic(1), [])
    assert assessment.needs_heal is False and assessment.viable_when_healed is True


class FakeParty(list):
    """A party that is iterable like the real one, with ``non_eggs``."""

    @property
    def non_eggs(self):
        return [member for member in self if not getattr(member, "is_egg", False)]


def make_loop(lead, encounters, *others):
    controller = loop_module.CampaignPreparationLoopController()
    patches = (
        patch.object(loop_module, "get_party", lambda: FakeParty([lead, *others])),
        patch.object(loop_module, "land_encounters_for_map", lambda map_id: encounters),
        patch.object(loop_module, "get_player_location", lambda: ((0, 16), (1, 1))),
        patch.object(loop_module, "print_always", lambda message: None),
    )
    return controller, patches


def run_assessment(controller, patches):
    for item in patches:
        item.start()
    try:
        controller._assess_lead_health()
    finally:
        for item in patches:
            item.stop()


def test_loop_heals_a_low_lead_instead_of_continuing_to_train():
    controller, patches = make_loop(torchic(5), ROUTE_101)
    run_assessment(controller, patches)
    assert controller._needs_healing is True
    assert controller._unsafe_reason is None


def test_loop_stops_instead_of_cycling_through_the_center_when_the_map_is_too_strong():
    controller, patches = make_loop(torchic(), table(("Wingull", 14)))
    run_assessment(controller, patches)
    assert controller._needs_healing is False
    assert controller._unsafe_reason is not None


def test_a_healthy_lead_on_a_safe_map_keeps_training():
    controller, patches = make_loop(torchic(), ROUTE_101)
    run_assessment(controller, patches)
    assert controller._needs_healing is False and controller._unsafe_reason is None


def test_battle_end_hook_applies_the_assessment():
    lead = torchic(5)
    controller, patches = make_loop(lead, ROUTE_101)
    controller.battle_strategy = lambda: SimpleNamespace(
        pokemon_can_battle=lambda pokemon: True,  # the legacy rule says "fine"
        party_can_battle=lambda: True,
    )
    for item in patches:
        item.start()
    try:
        controller.on_battle_ended()
    finally:
        for item in patches:
            item.stop()
    assert controller._needs_healing is True
