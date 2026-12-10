"""One safety definition: exposure plans, training lines, and the run 25 scenario (a Lv4 Wurmple that rotates with a Mudkip)."""

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import campaign_preparation_loop as loop_module
from modules.nuzlocke.exposure_safety import (
    ENTERS_MID_FIGHT,
    FIGHTS_THE_ENCOUNTER,
    SWAPS_OUT_FIRST,
    ExposurePlan,
    SafetyStandard,
    TrainingMode,
    assess_exposure,
    assess_training_line,
    hp_floor,
)
from modules.nuzlocke.training_targets import training_partners
from modules.nuzlocke.wild_threat import WildThreat, assess_training_health
from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_readiness import _neutral_stats


def mon(name, level, moves, hp=None):
    species = get_species_by_name(name)
    stats = _neutral_stats(species, level)
    return SimpleNamespace(
        species=species,
        level=level,
        stats=stats,
        nickname=name,
        total_hp=stats.hp,
        current_hp=stats.hp if hp is None else hp,
        ability=None,
        is_egg=False,
        total_exp=level**3,
        moves=tuple(SimpleNamespace(move=get_move_by_name(m), pp=20) for m in moves),
    )


def table(*rows):
    return tuple(
        SimpleNamespace(species=get_species_by_name(n), min_level=lo, max_level=hi, encounter_rate=rate)
        for n, lo, hi, rate in rows
    )


# Route 104's south table, with the Taillow whose Peck critical was the run 25 verdict.
ROUTE_104 = table(("Wurmple", 4, 5, 45), ("Zigzagoon", 4, 5, 25), ("Taillow", 4, 5, 20), ("Poochyena", 4, 4, 10))


class TestExposurePlans:
    threat = WildThreat(normal_max=14, critical_max=28, species="Taillow", move="Peck")

    def test_the_encounter_plan_keeps_todays_floor(self):
        assert hp_floor(self.threat, FIGHTS_THE_ENCOUNTER) == self.threat.safe_hp_floor() == 29

    def test_one_foe_action_needs_to_survive_a_single_critical(self):
        assert hp_floor(self.threat, ENTERS_MID_FIGHT) == 29
        assert hp_floor(WildThreat(5, 9, "X", "Y"), ENTERS_MID_FIGHT) == 10

    def test_leaving_before_the_foe_acts_needs_only_to_be_alive(self):
        assert hp_floor(self.threat, SWAPS_OUT_FIRST) == 1

    def test_more_actions_scale_the_ordinary_hits(self):
        assert hp_floor(WildThreat(10, 15, "X", "Y"), ExposurePlan("three", 3)) == 31

    def test_only_the_worst_case_standard_exists(self):
        with pytest.raises(ValueError):
            hp_floor(self.threat, FIGHTS_THE_ENCOUNTER, "probability")  # type: ignore[arg-type]
        assert SafetyStandard.WORST_CASE.value == "worst_case"


class TestAssessExposure:
    def test_it_is_exactly_the_old_training_health_verdict_for_a_member_that_fights(self):
        for hp in (1, 5, 10, 20, None):
            member = mon("Treecko", 9, ("Pound", "Absorb"), hp)
            assert assess_exposure(member, ROUTE_104, FIGHTS_THE_ENCOUNTER) == assess_training_health(member, ROUTE_104)

    def test_a_trainee_that_swaps_out_first_is_viable_where_fighting_would_not_be(self):
        wurmple = mon("Wurmple", 4, ("Tackle",))
        assert assess_exposure(wurmple, ROUTE_104, FIGHTS_THE_ENCOUNTER).viable_when_healed is False
        assert assess_exposure(wurmple, ROUTE_104, SWAPS_OUT_FIRST).viable_when_healed is True

    def test_no_threat_estimate_is_not_a_safe_verdict(self):
        verdict = assess_exposure(mon("Treecko", 9, ("Pound",)), (), FIGHTS_THE_ENCOUNTER)
        assert verdict.needs_heal is False and verdict.floor is None and "no wild threat estimate" in verdict.reason


class TestTrainingLine:
    wurmple = mon("Wurmple", 4, ("Tackle",))
    mudkip = mon("Mudkip", 10, ("Tackle", "Water Gun", "Growl"))

    def test_the_run_25_pair_rotates_on_route_104(self):
        line = assess_training_line(self.wurmple, [self.mudkip], ROUTE_104)
        assert line.mode is TrainingMode.ROTATION and line.viable
        assert line.partner is self.mudkip and line.floor is not None

    def test_without_a_partner_the_same_trainee_is_unsafe(self):
        line = assess_training_line(self.wurmple, [], ROUTE_104)
        assert line.mode is TrainingMode.UNSAFE and "no partner" in line.reason

    def test_a_partner_that_cannot_train_the_map_does_not_help(self):
        line = assess_training_line(self.wurmple, [mon("Zigzagoon", 4, ("Tackle",))], ROUTE_104)
        assert line.mode is TrainingMode.UNSAFE

    def test_a_member_that_can_train_alone_does_not_need_a_partner(self):
        assert assess_training_line(self.mudkip, [], ROUTE_104).mode is TrainingMode.ALONE

    def test_a_table_of_swap_hazard_species_blocks_rotation(self):
        line = assess_training_line(self.wurmple, [self.mudkip], ROUTE_104, swap_hazard_fraction=0.8)
        assert line.mode is TrainingMode.UNSAFE and "rotation is blocked" in line.reason

    def test_a_hurt_partner_is_chosen_last_but_still_makes_the_line_viable(self):
        hurt = mon("Mudkip", 10, ("Tackle", "Water Gun"), hp=3)
        healthy = mon("Mudkip", 11, ("Tackle", "Water Gun"))
        assert assess_training_line(self.wurmple, [hurt, healthy], ROUTE_104).partner is healthy
        only_hurt = assess_training_line(self.wurmple, [hurt], ROUTE_104)
        assert only_hurt.mode is TrainingMode.ROTATION and only_hurt.needs_heal


class TestPartners:
    @staticmethod
    def identity(pokemon):
        return pokemon.nickname

    def test_partners_are_the_living_members_that_are_not_the_trainee_or_blocked_at_their_target(self):
        trainee = mon("Wurmple", 4, ("Tackle",))
        ready = mon("Mudkip", 10, ("Tackle",))
        at_target = mon("Treecko", 12, ("Pound",))
        fainted = mon("Poochyena", 5, ("Tackle",), hp=0)
        party = [trainee, ready, at_target, fainted]
        targets = {"Treecko": 12}
        partners = training_partners(trainee, party, targets, identity_of=self.identity)
        assert [p.nickname for p in partners] == ["Mudkip"]


class FakeParty(list):
    @property
    def non_eggs(self):
        return [m for m in self if not getattr(m, "is_egg", False)]


def run_gate(lead, *others, encounters=ROUTE_104, targets=None):
    controller = loop_module.CampaignPreparationLoopController()
    with (
        patch.object(loop_module, "get_party", lambda: FakeParty([lead, *others])),
        patch.object(loop_module, "land_encounters_for_map", lambda map_id: encounters),
        patch.object(loop_module, "get_player_location", lambda: ((0, 19), (1, 1))),
        patch.object(loop_module, "print_always", lambda message: None),
        patch.object(loop_module.context, "campaign_training_targets", targets, create=True),
        patch("modules.nuzlocke.identity.PokemonIdentity.from_pokemon", lambda p: p.nickname),
    ):
        controller._assess_lead_health()
    return controller


def test_the_loop_gate_accepts_the_run_25_pair_instead_of_raising_training_map_unsafe():
    """Run 25: Lv4 Wurmple leading, Lv10 Mudkip on the bench, Taillow on the table: 'unsafe even at full HP (18)'."""

    controller = run_gate(mon("Wurmple", 4, ("Tackle",)), mon("Mudkip", 10, ("Tackle", "Water Gun", "Growl")))
    assert controller._unsafe_reason is None


def test_the_loop_gate_still_stops_when_nobody_can_train_the_map():
    controller = run_gate(mon("Wurmple", 4, ("Tackle",)))
    assert controller._unsafe_reason is not None and "no partner" in controller._unsafe_reason


def test_the_loop_gate_heals_when_the_rotation_partner_is_below_its_floor():
    controller = run_gate(mon("Wurmple", 4, ("Tackle",)), mon("Mudkip", 10, ("Tackle", "Water Gun"), hp=3))
    assert controller._unsafe_reason is None and controller._needs_healing is True


def test_the_loop_gate_does_not_use_a_partner_blocked_at_its_target():
    controller = run_gate(
        mon("Wurmple", 4, ("Tackle",)),
        mon("Mudkip", 10, ("Tackle", "Water Gun", "Growl")),
        targets={"Mudkip": 10},
    )
    assert controller._unsafe_reason is not None


# -- the structural rule: nobody else computes a floor ---------------------------------------------------------------------


def test_preparation_code_does_not_compute_its_own_safety_floor():
    """The safety floor is exposure_safety's. A new caller that does its own max(2 * normal, critical) arithmetic would reopen run 25."""

    root = Path(__file__).resolve().parents[1] / "modules"
    allowed = {"nuzlocke/exposure_safety.py", "nuzlocke/wild_threat.py"}
    pattern = re.compile(r"safe_hp_floor\(|2\s*\*\s*\w*normal_max|\.critical_max\s*\)\s*\+\s*1")
    offenders = []
    for path in sorted(root.glob("nuzlocke/*.py")):
        relative = f"nuzlocke/{path.name}"
        if relative in allowed:
            continue
        if pattern.search(path.read_text()):
            offenders.append(relative)
    assert offenders == [], f"computes a safety floor outside exposure_safety: {offenders}"


# --- "Safe" is survivable with recovery, not "not threatened at all" (owner decision 2026-11-20, after run 27) -----------------------

ROUTE_102_RUN_9 = table(
    ("Lotad", 3, 3, 10),
    ("Lotad", 4, 4, 10),
    ("Poochyena", 3, 3, 20),
    ("Poochyena", 4, 4, 10),
    ("Ralts", 4, 4, 4),
    ("Wurmple", 3, 3, 20),
    ("Wurmple", 4, 4, 10),
    ("Zigzagoon", 3, 3, 5),
    ("Zigzagoon", 4, 4, 5),
)


class TestSurvivableButSlow:
    def test_a_lone_member_that_survives_but_cannot_finish_the_fights_still_trains(self):
        """Run 27: a lone Lv5 starter was refused ('finish only 20%') and the bot spun 3,500 times instead of training it."""

        wingull = mon("Wingull", 3, ("Growl", "Water Gun"))
        line = assess_training_line(wingull, [], ROUTE_102_RUN_9)
        assert line.mode is TrainingMode.SURVIVES_ALONE
        assert line.viable and not line.efficient
        assert "slowly" in line.reason and "finish only" in line.reason

    def test_a_member_that_cannot_survive_the_table_even_healed_is_still_unsafe(self):
        brittle = mon("Wurmple", 3, ("Tackle",))
        dangerous = table(("Poochyena", 14, 14, 100))
        assert assess_training_health(brittle, dangerous).viable_when_healed is False
        line = assess_training_line(brittle, [], dangerous)
        assert line.mode is TrainingMode.UNSAFE and not line.viable

    def test_an_efficient_partner_is_still_preferred_to_training_slowly_alone(self):
        wingull = mon("Wingull", 3, ("Growl", "Water Gun"))
        carry = mon("Treecko", 9, ("Pound", "Leer", "Absorb"))
        assert assess_training_line(wingull, [carry], ROUTE_102_RUN_9).mode is TrainingMode.ROTATION

    def test_a_blocked_rotation_falls_back_to_slow_training_rather_than_nothing(self):
        wingull = mon("Wingull", 3, ("Growl", "Water Gun"))
        carry = mon("Treecko", 9, ("Pound", "Leer", "Absorb"))
        line = assess_training_line(wingull, [carry], ROUTE_102_RUN_9, swap_hazard_fraction=0.9)
        assert line.mode is TrainingMode.SURVIVES_ALONE and "rotation is blocked" in line.reason

    def test_an_efficient_member_is_efficient(self):
        carry = mon("Treecko", 9, ("Pound", "Leer", "Absorb"))
        line = assess_training_line(carry, [], ROUTE_102_RUN_9)
        assert line.mode is TrainingMode.ALONE and line.efficient


def test_map_ranking_lists_an_efficient_map_before_a_survivable_slow_one_and_keeps_the_slow_one():
    from modules.nuzlocke.training_maps import rank_training_maps

    wingull = mon("Wingull", 3, ("Growl", "Water Gun"))
    easy = table(("Wurmple", 2, 2, 100))
    options = rank_training_maps(wingull, [((0, 1), 10, ROUTE_102_RUN_9), ((0, 2), 200, easy)])
    flags = {option.map_id: option.finish_limited for option in options}
    assert flags[(0, 1)] is True  # kept: survivable
    if (0, 2) in flags:
        assert options[0].map_id == (0, 2) and flags[(0, 2)] is False
