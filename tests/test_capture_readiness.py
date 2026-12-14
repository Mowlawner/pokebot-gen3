"""A fled first encounter is burned, so the party must be able to carry the capture first."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_strategies.nuzlocke_level_balancing import NuzlockeLevelBalancingBattleStrategy
from modules.nuzlocke.field_lead import CampaignFieldLeadContext, FieldEncounterThreat
from modules.nuzlocke.encounter_catalog import EncounterMethod
from modules.nuzlocke.wild_threat import capture_party_unsafe, worst_wild_threat
from modules.pokemon import get_species_by_name
from modules.trainer_readiness import _trainer_battler


def table(*entries):
    return [SimpleNamespace(species=get_species_by_name(name), min_level=2, max_level=level) for name, level in entries]


ROUTE_103 = table(("Zigzagoon", 3), ("Poochyena", 3), ("Wurmple", 3))


def member(species, level, hp, total=None, **extra):
    battler = _trainer_battler(species, level)
    total = battler.stats.hp if total is None else total
    return SimpleNamespace(
        species=battler.species,
        level=level,
        stats=battler.stats,
        ability=None,
        current_hp=hp,
        total_hp=total,
        is_egg=False,
        total_exp=level * 100,
        moves=(),
        **extra,
    )


def test_run_13_route_103_party_is_flagged_unsafe():
    # Lv3 Wurmple 15/15 cannot take two worst hits; Torchic was at 12/23, Poochyena at 6/18.
    party = [member("Wurmple", 3, 15, 15), member("Torchic", 7, 12, 23), member("Poochyena", 4, 6, 18)]
    threat = worst_wild_threat(party[1], ROUTE_103)
    assert threat is not None and 2 * threat.critical_max + 1 > 12  # hurt Torchic is below the floor
    assert capture_party_unsafe(party, ROUTE_103) is True


def test_a_healed_torchic_makes_the_party_safe():
    party = [member("Wurmple", 3, 15, 15), member("Torchic", 7, 23, 23), member("Poochyena", 4, 6, 18)]
    assert capture_party_unsafe(party, ROUTE_103) is False


def test_healing_cannot_help_when_nobody_clears_the_floor_even_at_full_hp():
    strong = table(("Wingull", 14), ("Zigzagoon", 14))
    party = [member("Torchic", 5, 19, 19)]
    assert capture_party_unsafe(party, strong) is False  # do not block forever on a heal that cannot fix it


def test_no_table_gives_no_opinion():
    assert capture_party_unsafe([member("Torchic", 5, 3, 19)], []) is None


def test_fainted_members_are_ignored():
    party = [member("Torchic", 7, 0, 23)]
    assert capture_party_unsafe(party, ROUTE_103) is None


def capture_context(objective="obtain_encounter:0:18"):
    zigzagoon = get_species_by_name("Zigzagoon")
    return CampaignFieldLeadContext(
        objective_id=objective,
        current_map=(0, 18),
        objective_map=(0, 18),
        route_maps=((0, 18),),
        threats=(FieldEncounterThreat((0, 18), zigzagoon, 50, 2, 3, EncounterMethod.LAND),),
        encounter_level_ceiling=5,
        route_cost=5,
        source="objective_route_corridor",
    )


def lead_for(context_value, party):
    strategy = NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)
    with (
        patch("modules.battle_strategies.nuzlocke_level_balancing.get_party", return_value=tuple(party)),
        patch(
            "modules.battle_strategies.nuzlocke_level_balancing._eligible_indices",
            return_value=tuple(range(len(party))),
        ),
        patch.object(strategy, "pokemon_can_battle", return_value=True),
        patch.object(strategy, "_field_lead_candidate", return_value=0),
        patch("modules.battle_strategies.nuzlocke_level_balancing._log_field_lead_decision"),
    ):
        return strategy._capture_lead_candidate(context_value)


def test_capture_lead_is_the_sturdiest_member_not_the_weakest():
    party = [member("Wurmple", 3, 15, 15), member("Torchic", 7, 23, 23)]
    assert lead_for(capture_context(), party) == 1


def test_non_capture_objectives_keep_the_training_rule():
    party = [member("Wurmple", 3, 15, 15), member("Torchic", 7, 23, 23)]
    assert lead_for(capture_context("complete_intro_rival"), party) is None


def woods_context():
    slakoth = get_species_by_name("Slakoth")
    return CampaignFieldLeadContext(
        objective_id="obtain_encounter:24:11",
        current_map=(24, 11),
        objective_map=(24, 11),
        route_maps=((24, 11),),
        threats=(FieldEncounterThreat((24, 11), slakoth, 15, 5, 6, EncounterMethod.LAND),),
        encounter_level_ceiling=6,
        route_cost=5,
        source="objective_route_corridor",
    )


def test_when_nobody_has_a_positive_margin_the_sturdiest_member_still_leads():
    # Run 23: every member's HP was below twice the Woods' worst conservative hit, so the usual rule put the
    # weakest member (a Lv2 Zigzagoon) in front and it had to switch out under a free hit before every flee.
    party = [member("Zigzagoon", 2, 13, 13), member("Torchic", 7, 23, 23)]
    assert lead_for(woods_context(), party) == 1


def test_conservative_estimate_is_never_below_the_expected_case_and_can_be_a_full_hit_higher():
    wingull = table(("Wingull", 3))
    torchic = member("Torchic", 5, 19, 19)
    expected = worst_wild_threat(torchic, wingull)
    cautious = worst_wild_threat(torchic, wingull, conservative=True)
    assert cautious.normal_max >= expected.normal_max
    # Integer damage cliffs: one stat point turns 8 into 12 for a Lv3 Wingull's Water Gun on a Lv5 Torchic.
    assert (expected.normal_max, cautious.normal_max) == (8, 12)


def test_the_heal_check_uses_the_exact_planner_math_so_it_fires_only_when_healing_buys_coverage():
    wurmple = table(("Wurmple", 3))
    # Lv12 Torchic at 5/40: its exact faint risk against a Lv3 Wurmple is 41% now and 0% healed.
    assert capture_party_unsafe([member("Torchic", 12, 5, 40)], wurmple) is True
    # Already as capable as it will get: no heal.
    assert capture_party_unsafe([member("Torchic", 12, 40, 40)], wurmple) is False


def test_a_heal_that_buys_coverage_is_requested_even_against_a_super_effective_hitter():
    # Open-loop, a Lv12 Torchic kept a 7% faint risk against a Lv3 Wingull (Water Gun is super effective) even healed, so no heal could help. With certain
    # escape the capture is judged turn by turn: healed (40/40) the Torchic captures at about 65% with no risk of fainting, at 12/40 it cannot
    # (a critical Water Gun could faint it), so a heal does buy coverage.
    wingull = table(("Wingull", 3))
    assert capture_party_unsafe([member("Torchic", 12, 12, 40)], wingull) is True
    assert capture_party_unsafe([member("Torchic", 12, 40, 40)], wingull) is False


_UNSET = object()


def mandatory_lead(party, *, objective="complete_petalburg_woods", mandatory=_UNSET, ceiling=None, assessments=None):
    from modules.nuzlocke.field_lead import CampaignFieldLeadContext

    strategy = NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)
    field_context = CampaignFieldLeadContext(
        objective_id=objective,
        current_map=(24, 11),
        objective_map=(24, 11),
        route_maps=((24, 11),),
        threats=(),
        encounter_level_ceiling=None,
        route_cost=5,
        source="objective_route_corridor",
    )
    fake_context = SimpleNamespace(
        campaign_mandatory_battle_objective=objective if mandatory is _UNSET else mandatory,
        campaign_preparation_ceiling=ceiling,
        campaign_trainer_readiness=None if assessments is None else SimpleNamespace(lead_assessments=assessments),
    )
    with (
        patch("modules.battle_strategies.nuzlocke_level_balancing.get_party", return_value=tuple(party)),
        patch(
            "modules.battle_strategies.nuzlocke_level_balancing._eligible_indices",
            return_value=tuple(range(len(party))),
        ),
        patch("modules.battle_strategies.nuzlocke_level_balancing.context", fake_context),
        patch.object(strategy, "pokemon_can_battle", return_value=True),
    ):
        return strategy._mandatory_battle_lead_candidate(field_context)


def assessment(party_index, *, safe=False, complete=True, win=0.5, faint=0.2):
    return SimpleNamespace(
        party_index=party_index,
        rank=(safe, complete, win, -faint, -party_index),
    )


def test_a_mandatory_trainer_is_led_by_the_member_with_the_best_assessed_odds_not_the_highest_level():
    # A Lv9 Mudkip loses to a Grass-type trainer; the readiness search says the Lv5 Wurmple has the better line.
    party = [member("Wurmple", 5, 20, 20), member("Mudkip", 9, 28, 28)]
    odds = [assessment(0, win=0.8, faint=0.05), assessment(1, win=0.3, faint=0.4)]
    assert mandatory_lead(party, assessments=odds) == 0


def test_safe_lines_outrank_a_higher_win_probability_without_one():
    party = [member("Wurmple", 5, 20, 20), member("Mudkip", 9, 28, 28)]
    odds = [assessment(0, safe=False, win=0.95), assessment(1, safe=True, win=0.9)]
    assert mandatory_lead(party, assessments=odds) == 1


def test_without_assessments_the_highest_level_largest_hp_member_leads():
    party = [member("Wurmple", 2, 13, 13), member("Mudkip", 9, 28, 28), member("Poochyena", 3, 15, 15)]
    assert mandatory_lead(party) == 1
    assert mandatory_lead(party, assessments=()) == 1


def test_an_assessed_lead_that_is_not_in_the_current_party_is_ignored():
    party = [member("Wurmple", 2, 13, 13), member("Mudkip", 9, 28, 28)]
    odds = [assessment(-1, win=0.99), assessment(0, win=0.4)]
    assert mandatory_lead(party, assessments=odds) == 0


def test_the_best_lead_rule_waits_until_preparation_is_over():
    party = [member("Wurmple", 2, 13, 13), member("Mudkip", 9, 28, 28)]
    assert mandatory_lead(party, ceiling=9) is None


def test_the_best_lead_rule_applies_only_to_the_mandatory_objective():
    party = [member("Wurmple", 2, 13, 13), member("Mudkip", 9, 28, 28)]
    assert mandatory_lead(party, mandatory=None) is None
    assert mandatory_lead(party, objective="obtain_encounter:0:16", mandatory="complete_petalburg_woods") is None


def test_equal_levels_without_assessments_prefer_the_larger_hp_pool():
    party = [member("Wurmple", 5, 20, 20), member("Poochyena", 5, 22, 22)]
    assert mandatory_lead(party) == 1


def safe_assessment(party_index, first_foe, *, level=5, faint=0.0, safe=True, complete=True):
    return SimpleNamespace(
        party_index=party_index,
        safe=safe,
        complete=complete,
        maximum_faint_probability=faint,
        rank=(safe, complete, 0.99, -faint, -party_index),
        lines=(SimpleNamespace(opponent_species=first_foe, opponent_level=level),),
    )


def trainee_first_marker(party, assessments, assigned="lowest", **kwargs):
    """Run the mandatory lead choice and return ``(lead, marker)`` where marker is the one-shot rotation."""

    from modules.nuzlocke.field_lead import CampaignFieldLeadContext

    strategy = NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)
    objective = "complete_petalburg_woods"
    field_context = CampaignFieldLeadContext(
        objective_id=objective,
        current_map=(24, 11),
        objective_map=(24, 11),
        route_maps=((24, 11),),
        threats=(),
        encounter_level_ceiling=None,
        route_cost=5,
        source="objective_route_corridor",
    )
    fake_context = SimpleNamespace(
        campaign_mandatory_battle_objective=objective,
        campaign_preparation_ceiling=None,
        campaign_trainer_readiness=SimpleNamespace(lead_assessments=assessments),
        campaign_trainee_first_rotation=None,
        # The standing training assignment decides who opens ("lowest" = the lowest-level member, None = nobody is assigned).
        campaign_training_assignment=(
            None
            if assigned is None
            else SimpleNamespace(
                identity=min(party, key=lambda m: m.level).species.name if assigned == "lowest" else assigned
            )
        ),
    )
    with (
        patch(
            "modules.battle_strategies.nuzlocke_level_balancing.PokemonIdentity.from_pokemon",
            side_effect=lambda pokemon: pokemon.species.name,
        ),
        patch("modules.battle_strategies.nuzlocke_level_balancing.get_party", return_value=tuple(party)),
        patch(
            "modules.battle_strategies.nuzlocke_level_balancing._eligible_indices",
            return_value=tuple(range(len(party))),
        ),
        patch("modules.battle_strategies.nuzlocke_level_balancing.context", fake_context),
        patch.object(strategy, "pokemon_can_battle", return_value=True),
    ):
        lead = strategy._mandatory_battle_lead_candidate(field_context)
    return lead, fake_context.campaign_trainee_first_rotation


def test_the_trainee_leads_a_mandatory_trainer_when_it_can_swap_out_before_the_first_foe_acts():
    party = [member("Wurmple", 3, 20, 20), member("Mudkip", 9, 28, 28)]
    lead, marker = trainee_first_marker(party, [safe_assessment(1, "Zigzagoon")])
    assert lead == 0
    assert marker == (0, 1, "complete_petalburg_woods")


def test_a_first_foe_with_a_trapping_ability_keeps_the_best_odds_member_in_front():
    party = [member("Wurmple", 3, 20, 20), member("Mudkip", 9, 28, 28)]
    lead, marker = trainee_first_marker(party, [safe_assessment(1, "Trapinch")])
    assert lead == 1 and marker is None


def test_a_partner_without_a_safe_complete_assessment_never_lets_the_trainee_lead():
    party = [member("Wurmple", 3, 20, 20), member("Mudkip", 9, 28, 28)]
    for assessment_ in (
        safe_assessment(1, "Zigzagoon", safe=False),
        safe_assessment(1, "Zigzagoon", faint=0.04),
        safe_assessment(1, "Zigzagoon", complete=False),
    ):
        lead, marker = trainee_first_marker(party, [assessment_])
        assert lead == 1 and marker is None


def test_the_lead_stays_when_the_best_odds_member_is_already_the_lowest_level():
    party = [member("Wurmple", 3, 20, 20), member("Mudkip", 9, 28, 28)]
    lead, marker = trainee_first_marker(party, [safe_assessment(0, "Zigzagoon")])
    assert lead == 0 and marker is None


def test_capture_lead_is_only_for_the_area_being_hunted_not_the_way_there():
    # Run 15: the sturdy starter led every Route 102 trainer on the way to the Woods and the bench never took part.
    party = [member("Zigzagoon", 2, 13, 13), member("Torchic", 7, 23, 23)]
    en_route = woods_context()
    from dataclasses import replace

    en_route = replace(en_route, current_map=(0, 17))
    assert lead_for(en_route, party) is None
    assert lead_for(woods_context(), party) == 1


def test_without_a_training_assignment_the_best_odds_member_leads_even_if_someone_is_weaker():
    party = [member("Wurmple", 3, 20, 20), member("Mudkip", 9, 28, 28)]
    lead, marker = trainee_first_marker(party, [safe_assessment(1, "Zigzagoon")], assigned=None)
    assert lead == 1 and marker is None


def test_only_the_assigned_trainee_opens_not_whoever_has_the_lowest_level():
    party = [member("Wurmple", 3, 20, 20), member("Lotad", 4, 20, 20), member("Mudkip", 9, 28, 28)]
    lead, marker = trainee_first_marker(party, [safe_assessment(2, "Zigzagoon")], assigned="Lotad")
    assert lead == 1 and marker == (1, 2, "complete_petalburg_woods")


def test_a_trainee_whose_own_line_is_safe_leads_and_fights_with_no_swap_planned():
    party = [member("Wurmple", 3, 20, 20), member("Mudkip", 9, 28, 28)]
    own = safe_assessment(0, "Zigzagoon", faint=0.0)
    lead, marker = trainee_first_marker(party, [own, safe_assessment(1, "Zigzagoon")])
    assert lead == 0 and marker is None


def test_a_trainee_whose_own_line_risks_a_faint_still_opens_and_swaps():
    party = [member("Wurmple", 3, 20, 20), member("Mudkip", 9, 28, 28)]
    risky = safe_assessment(0, "Zigzagoon", faint=0.2)
    lead, marker = trainee_first_marker(party, [risky, safe_assessment(1, "Zigzagoon")])
    assert lead == 0 and marker == (0, 1, "complete_petalburg_woods")


def test_the_solo_line_comes_from_a_move_root_only():
    from modules.battle_expectiminimax import SearchResultCategory
    from modules.battle_planner import PlannerAction

    strategy = NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)
    result = SimpleNamespace(
        complete=True,
        category=SearchResultCategory.TERMINAL_COMPLETE,
        win_probability=0.99,
        active_faint_probability=0.0,
        party_wipe_probability=0.0,
    )
    state = SimpleNamespace(
        own_side=SimpleNamespace(active_battler=SimpleNamespace(party_index=0, current_hp=10)),
        opponent=SimpleNamespace(
            active_battler=SimpleNamespace(current_hp=20, species=SimpleNamespace(name="Zigzagoon"))
        ),
        current_turn=1,
    )
    move_decision = SimpleNamespace(action=PlannerAction.UseMove, stochastic_result=result)
    with patch.object(strategy, "_plan_without_blocking", return_value=move_decision):
        assert strategy._solo_line_facts(state) == (True, 0.99, 0.0, 0.0)
    # the decision is kept for the fall-through, so the planner is not searched a second time
    assert strategy._prefetched_plan[1] is move_decision
    with patch.object(
        strategy,
        "_plan_without_blocking",
        return_value=SimpleNamespace(action=PlannerAction.SwitchPokemon, stochastic_result=result),
    ):
        assert strategy._solo_line_facts(state) is None


def test_a_prefetched_plan_is_used_once_and_never_searched_again():
    from modules.battle_strategies.campaign import CampaignExpectiminimaxStrategy, _plan_signature

    strategy = NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)
    state = SimpleNamespace(
        own_side=SimpleNamespace(active_battler=SimpleNamespace(party_index=0, current_hp=10)),
        opponent=SimpleNamespace(
            active_battler=SimpleNamespace(current_hp=20, species=SimpleNamespace(name="Zigzagoon"))
        ),
        current_turn=1,
    )
    kept = object()
    strategy._prefetched_plan = (_plan_signature(state), kept)
    with (
        patch("modules.battle_strategies.campaign._background_planning_enabled", return_value=False),
        patch("modules.battle_strategies.campaign.plan_battle_state", return_value="searched") as searched,
    ):
        assert CampaignExpectiminimaxStrategy._plan_without_blocking(strategy, state) is kept
        searched.assert_not_called()
        # consumed: the next call searches
        assert CampaignExpectiminimaxStrategy._plan_without_blocking(strategy, state) == "searched"
        # a plan prefetched for a different battle state is dropped, not used
        strategy._prefetched_plan = (("stale",), kept)
        assert CampaignExpectiminimaxStrategy._plan_without_blocking(strategy, state) == "searched"


def route_104_context():
    from tests.test_training_independence import ROUTE_104_ROWS, full_table

    table_rows = full_table(ROUTE_104_ROWS)
    threats = tuple(
        FieldEncounterThreat(
            (0, 19), entry.species, entry.encounter_rate, entry.min_level, entry.max_level, EncounterMethod.LAND
        )
        for entry in table_rows
    )
    return (
        CampaignFieldLeadContext(
            objective_id="obtain_encounter:0:19",
            current_map=(0, 19),
            objective_map=(0, 19),
            route_maps=((0, 19),),
            threats=threats,
            encounter_level_ceiling=5,
            route_cost=5,
            source="objective_route_corridor",
        ),
        table_rows,
    )


def test_a_hurt_wingull_does_not_lead_the_route_104_hunt_over_a_full_hp_treecko():
    """Run 143050: Taillow's Peck (super effective on Treecko) was the table's worst hit, so the margin rule put the 10/19 Wingull in front of the
    23/23 Treecko, which carries every other species on the route. The lead is now the member that carries the most of the table at its HP.
    """

    context_value, table_rows = route_104_context()
    party = [
        member("Wurmple", 3, 9, 15),
        member("Treecko", 7, 23, 23),
        member("Zigzagoon", 4, 11, 17),
        member("Wingull", 5, 10, 19),
    ]
    with patch("modules.nuzlocke.wild_threat.land_encounters_for_map", return_value=table_rows):
        assert lead_for(context_value, party) == 1


def test_the_lead_choice_uses_the_hp_a_member_has_now_not_its_full_hp():
    context_value, table_rows = route_104_context()
    full = [
        member("Wurmple", 3, 15, 15),
        member("Treecko", 7, 23, 23),
        member("Zigzagoon", 4, 17, 17),
        member("Wingull", 5, 19, 19),
    ]
    hurt_treecko = [
        member("Wurmple", 3, 15, 15),
        member("Treecko", 7, 4, 23),
        member("Zigzagoon", 4, 17, 17),
        member("Wingull", 5, 19, 19),
    ]
    with patch("modules.nuzlocke.wild_threat.land_encounters_for_map", return_value=table_rows):
        assert lead_for(context_value, full) in (1, 2, 3)
        assert lead_for(context_value, hurt_treecko) != 1


def test_member_carry_scores_a_member_by_the_species_it_carries_at_its_current_hp():
    from modules.nuzlocke.capture_coverage import member_carry

    _context_value, table_rows = route_104_context()
    healthy = member_carry(member("Treecko", 7, 23, 23), table_rows)
    battered = member_carry(member("Treecko", 7, 3, 23), table_rows)
    assert healthy.total_weight == battered.total_weight > 0
    assert healthy.carried_weight > battered.carried_weight
    assert member_carry(member("Treecko", 7, 23, 23), ()) is None
