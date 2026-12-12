"""One lead decision for a boss fight (supervised run 130025, Brock): the plan, readiness and the field lead follow the same choice."""

from types import SimpleNamespace as NS

import pytest

from modules.nuzlocke.boss_lead import decide_boss_lead, line_evidence, worst_case_proof
from modules.nuzlocke.boss_plan import build_boss_plan

pytestmark = pytest.mark.unit

# Run 130025 at frame 600,850: Pidgey 0 (L11), George/Butterfree 1 (L11), Squirtle 2 (L14), Rattata 3 (L11, the assigned trainee).
PARTY = {0: ("Pidgey", 11), 1: ("Butterfree", 11), 2: ("Squirtle", 14), 3: ("Rattata", 11)}
ROSTER = (NS(species="Geodude", level=12), NS(species="Onix", level=14))


def result(win, faint=0.0, category="terminal_complete", loss=0.0):
    return NS(category=NS(value=category), win_probability=win, loss_probability=loss, active_faint_probability=faint)


def lead(index, name, geodude, onix, rank):
    lines = (
        NS(opponent_species="Geodude", opponent_level=12, result=geodude),
        NS(opponent_species="Onix", opponent_level=14, result=onix),
    )
    return NS(party_index=index, name=name, source="party", lines=lines, rank=rank)


def readiness(*assessments):
    return NS(lead_party_index=1, lead_name="George", lead_assessments=tuple(assessments))


def decide(trainee_geodude, *, others_safe=True, hazard=None, proofs=(), current_lead=0):
    members = dict(PARTY)
    others = result(1.0) if others_safe else result(0.6, 0.3)  # George and Benjamin against the first foe
    assessments = (
        lead(0, "Mary", result(0.3, 0.5), result(0.1, 0.9), (False, 0.3)),
        lead(1, "George", others, result(0.2, 0.7), (True, 1.0)),
        lead(2, "Benjamin", others, result(1.0), (True, 0.9)),
        lead(3, "Rattata", trainee_geodude, result(0.1, 0.9), (False, 0.1)),
    )
    state = readiness(*assessments)
    return decide_boss_lead(
        "defeat_brock",
        state,
        ROSTER,
        trainee=3,
        members=members,
        current_lead=current_lead,
        swap_out_hazard=hazard,
        proofs=proofs,
    )


def test_a_trainee_whose_own_line_finished_safe_keeps_the_lead_and_the_plan_names_it():
    decision = decide(result(1.0, 0.0))
    assert (decision.method, decision.lead_name, decision.safe_trainee_line) == ("trainee_fights", "Rattata", True)


def test_the_plan_reports_the_decided_lead_not_the_assessments_own_recommendation():
    decision = decide(result(1.0, 0.0))
    assessments = (
        lead(1, "George", result(1.0), result(0.2, 0.7), (True, 1.0)),
        lead(2, "Benjamin", result(1.0), result(1.0), (True, 0.9)),
        lead(3, "Rattata", result(1.0, 0.0), result(0.1, 0.9), (False, 0.1)),
    )
    plan = build_boss_plan("defeat_brock", readiness(*assessments), ROSTER, PARTY, decision)
    assert (plan.lead, plan.lead_name, plan.lead_species) == (3, "Rattata", "Rattata")
    assert plan.lead_decision is decision


def test_a_rejected_trainee_is_reordered_out_and_the_best_opener_leads():
    decision = decide(result(0.2, 0.6), hazard="Pursuit")
    assert decision.method == "reordered" and not decision.safe_trainee_line
    assert (decision.lead_name, decision.reordered) == ("George", True)  # Pidgey led; George now does
    assert "no safe trainee-led line" in decision.reason and "faint 60.0%" in decision.reason


def test_a_trainee_the_plan_can_hand_the_fight_to_opens_and_hands_over():
    members = {**PARTY, 1: ("Butterfree", 14)}  # George is above the trainee, so the hand-over is an EXP tag
    state = readiness(
        lead(1, "George", result(1.0), result(0.2, 0.7), (True, 1.0)),
        lead(3, "Rattata", result(0.2, 0.6), result(0.1, 0.9), (False, 0.1)),
        lead(2, "Benjamin", result(1.0), result(1.0), (True, 0.9)),
    )
    decision = decide_boss_lead("defeat_brock", state, ROSTER, trainee=3, members=members, current_lead=0)
    assert (decision.method, decision.lead_name, decision.finisher_name) == ("trainee_hands_over", "Rattata", "George")
    assert decision.safe_trainee_line and decision.reordered


def test_a_swap_out_hazard_keeps_the_trainee_out_of_front():
    decision = decide(result(0.2, 0.6), hazard="Pursuit")
    assert decision.method == "reordered" and "Pursuit" in decision.reason


def test_an_unfinished_trainee_line_is_not_trusted_and_not_discarded():
    unfinished = result(0.7, 0.0, category="horizon_projection", loss=0.1)  # 20% unresolved
    evidence = line_evidence(unfinished)
    assert not evidence.finished and evidence.faint_low == 0.0 and evidence.faint_high == pytest.approx(0.2)
    # Not safe on its own (the bound is 20%), and nothing covers it when swapping out is punished: the best opener leads.
    assert decide(unfinished, hazard="Pursuit").method == "reordered"
    assert decide(unfinished).method == "trainee_fights"  # a finished finisher line covers the unresolved branches


def test_an_unfinished_line_with_a_small_measured_risk_is_covered_by_a_finished_finisher():
    unfinished = result(0.9, 0.0, category="horizon_projection", loss=0.0)
    members = {**PARTY, 1: ("Butterfree", 14)}  # George is above the trainee, so the hand-over is an EXP tag
    state = readiness(
        lead(0, "Mary", result(0.3, 0.5), result(0.1, 0.9), (False, 0.3)),
        lead(1, "George", result(1.0), result(0.2, 0.7), (True, 1.0)),
        lead(3, "Rattata", unfinished, result(0.1, 0.9), (False, 0.1)),
        lead(2, "Benjamin", result(1.0), result(1.0), (True, 0.9)),
    )
    decision = decide_boss_lead("defeat_brock", state, ROSTER, trainee=3, members=members, current_lead=0)
    assert decision.method == "trainee_fights" and decision.safe_trainee_line and decision.finisher == 1
    assert "covers the rest" in decision.reason


def test_a_finished_line_beats_an_unfinished_one():
    finished_bad = line_evidence(result(0.3, 0.5))
    assert finished_bad.finished and finished_bad.faint_high == 0.5


def test_a_worst_case_proof_makes_the_line_risk_free_even_when_the_search_did_not_finish():
    unfinished = result(0.0, 0.0, category="incomplete")
    decision = decide(unfinished, proofs=(3,))
    assert decision.method == "trainee_fights" and "proven risk-free" in decision.reason


def _member(index, species, level, hp, move):
    from modules.pokemon import get_move_by_name
    from modules.trainer_readiness import TrainerReadinessMember

    return TrainerReadinessMember(index, "m", species, level, hp, hp, 20, (NS(move=get_move_by_name(move), pp=25),))


def test_the_worst_case_proof_needs_two_crits_of_room_and_a_first_hit_knockout():
    strong = _member(2, "Squirtle", 14, 60, "Water Gun")
    frail = _member(3, "Rattata", 11, 12, "Tackle")
    assert worst_case_proof(strong, "Geodude", 12, ("Tackle", "Rock Throw"))
    assert not worst_case_proof(frail, "Geodude", 12, ("Tackle", "Rock Throw"))  # cannot absorb two crits


def test_a_harmless_foe_status_move_does_not_void_the_proof():
    strong = _member(2, "Squirtle", 14, 60, "Water Gun")  # Water Gun's minimum roll is 51 against a 31 HP Geodude
    for move in ("Defense Curl", "Harden", "Mud Sport", "String Shot"):
        assert worst_case_proof(strong, "Geodude", 12, ("Tackle", move)), move
    # Our own attack or defence being lowered is folded into the worst case, and still leaves room here.
    assert worst_case_proof(strong, "Geodude", 12, ("Tackle", "Growl"))
    assert worst_case_proof(strong, "Geodude", 12, ("Tackle", "Tail Whip"))


def test_a_boost_the_arithmetic_bounds_voids_the_proof_only_when_it_breaks_the_survival_or_the_knockout():
    # Find a level whose minimum roll knocks Geodude out only without its Defense Curl boost.
    for level in range(5, 15):
        member = _member(2, "Squirtle", level, 200, "Water Gun")
        plain = worst_case_proof(member, "Geodude", 12, ("Tackle",))
        curled = worst_case_proof(member, "Geodude", 12, ("Tackle", "Defense Curl"))
        if plain and not curled:
            break
    else:
        pytest.fail("no level shows the boost breaking the knockout")
    assert plain and not curled
    # Survival: a hit that two crits only just fit under stops fitting once Screech (-2 Defense) is assumed.
    sturdy = _member(2, "Squirtle", 14, 60, "Water Gun")
    assert worst_case_proof(sturdy, "Geodude", 12, ("Rock Throw",))
    assert not worst_case_proof(sturdy, "Geodude", 12, ("Rock Throw", "Screech"))


def test_a_foe_move_that_could_change_who_acts_voids_the_proof():
    strong = _member(2, "Squirtle", 14, 200, "Water Gun")
    for move in (
        "Sleep Powder",
        "Stun Spore",
        "Supersonic",
        "Bide",
        "Rock Slide",
    ):  # sleep, paralysis, confusion, Bide, flinch
        assert not worst_case_proof(strong, "Geodude", 12, ("Tackle", move)), move
    assert not worst_case_proof(strong, "Geodude", 12, ("Tackle", "NoSuchMove"))  # unknown stays unknown


def test_a_hand_over_goes_to_the_safest_member_not_the_highest_level():
    members = {0: ("Pidgey", 11), 1: ("Butterfree", 20), 2: ("Squirtle", 8), 3: ("Rattata", 11)}
    state = readiness(
        lead(1, "George", result(0.9, 0.0), result(0.2, 0.7), (True, 0.9)),
        lead(2, "Benjamin", result(1.0, 0.0), result(1.0), (True, 1.0)),  # lower level, safer
        lead(3, "Rattata", result(0.2, 0.6), result(0.1, 0.9), (False, 0.1)),
    )
    decision = decide_boss_lead("defeat_brock", state, ROSTER, trainee=3, members=members, current_lead=0)
    assert (decision.method, decision.finisher_name) == ("trainee_hands_over", "Benjamin")
    assert decision.safe_trainee_line  # Benjamin is level 8, below the trainee: level does not matter


def test_no_assigned_trainee_leads_with_the_best_opener():
    state = readiness(lead(1, "George", result(1.0), result(1.0), (True, 1.0)))
    decision = decide_boss_lead("defeat_brock", state, ROSTER, trainee=None, members=PARTY, current_lead=0)
    assert (decision.method, decision.lead_name) == ("no_trainee", "George")


def _live(species, level, name, *, attacks=True):
    from modules.trainer_readiness import _trainer_battler

    battler = _trainer_battler(species, level)
    return NS(
        name=name,
        species=battler.species,
        level=level,
        stats=battler.stats,
        ability=None,
        current_hp=battler.stats.hp,
        total_hp=battler.stats.hp,
        is_egg=False,
        moves=(
            (NS(move=NS(name="Tackle", base_power=40), pp=35),)
            if attacks
            else (NS(move=NS(name="Harden", base_power=0), pp=30),)
        ),
    )


def _run_the_three_readers(trainee_geodude, *, finisher_level, others_safe=True, trainee_attacks=True):
    """The field-lead rule and the plan's log both ask for the decision; they must get the same object."""

    from unittest.mock import patch

    from modules.battle_strategies import nuzlocke_level_balancing as strategy_module

    party = (
        _live("Pidgey", 11, "Mary"),
        _live("Butterfree", finisher_level, "George"),
        _live("Squirtle", 14, "Benjamin"),
        _live("Rattata", 11, "Rattata", attacks=trainee_attacks),
    )
    checkpoint = NS(
        party=(NS(species="Geodude", level=12, moves=("Tackle",)), NS(species="Onix", level=14, moves=("Tackle",)))
    )
    state = readiness(
        lead(0, "Mary", result(0.3, 0.5), result(0.1, 0.9), (False, 0.3)),
        lead(1, "George", result(1.0) if others_safe else result(0.6, 0.3), result(0.2, 0.7), (True, 1.0)),
        lead(2, "Benjamin", result(1.0) if others_safe else result(0.6, 0.3), result(1.0), (True, 0.9)),
        lead(3, "Rattata", trainee_geodude, result(0.1, 0.9), (False, 0.1)),
    )
    fake_context = NS(
        campaign_mandatory_battle_objective="defeat_brock",
        campaign_preparation_ceiling=None,
        campaign_trainer_readiness=None,  # cleared by the refresh, as in the run
        campaign_boss_readiness=state,
        campaign_trainer_checkpoint=checkpoint,
        campaign_training_assignment=NS(identity="Rattata"),
        campaign_trainee_first_rotation=None,
    )
    strategy_module._boss_lead_memo.clear()
    strat = strategy_module.NuzlockeLevelBalancingBattleStrategy.__new__(
        strategy_module.NuzlockeLevelBalancingBattleStrategy
    )
    field_context = NS(objective_id="defeat_brock")
    with (
        patch.object(strategy_module, "get_party", return_value=party),
        patch.object(strategy_module, "_eligible_indices", return_value=(0, 1, 2, 3)),
        patch.object(strategy_module, "context", fake_context),
        patch.object(strategy_module.PokemonIdentity, "from_pokemon", side_effect=lambda pokemon: pokemon.name),
        patch.object(strat, "pokemon_can_battle", return_value=True),
    ):
        logged = strategy_module.boss_lead_decision("defeat_brock", state, checkpoint)
        field_lead = strat._mandatory_battle_lead_candidate(field_context)
        again = strategy_module.boss_lead_decision("defeat_brock", state, checkpoint)
    plan = build_boss_plan(
        "defeat_brock", state, checkpoint.party, {i: (p.species.name, p.level) for i, p in enumerate(party)}, logged
    )
    return logged, again, field_lead, plan, fake_context


def test_the_plan_the_log_and_the_field_lead_are_one_decision_when_the_trainee_keeps_the_lead():
    logged, again, field_lead, plan, _ = _run_the_three_readers(result(1.0, 0.0), finisher_level=11)
    assert again is logged  # one object, not two rulings that happen to agree
    assert (field_lead, plan.lead) == (3, 3) and logged.method == "trainee_fights"


def test_the_plan_the_log_and_the_field_lead_agree_when_the_trainee_is_rejected_and_the_party_is_reordered():
    logged, _, field_lead, plan, _ = _run_the_three_readers(result(0.2, 0.6), finisher_level=11, others_safe=False)
    assert logged.method == "reordered" and not logged.safe_trainee_line
    assert (field_lead, plan.lead, plan.lead_name) == (1, 1, "George")  # George, not the trainee, opens


def test_a_hand_over_leaves_the_opening_swap_marker_for_the_battle():
    logged, _, field_lead, plan, fake_context = _run_the_three_readers(result(0.2, 0.6), finisher_level=14)
    assert (logged.method, field_lead, plan.lead) == ("trainee_hands_over", 3, 3)
    assert plan.opener_hands_over
    assert fake_context.campaign_trainee_first_rotation == (3, 1, "defeat_brock")


def test_a_trainee_with_no_attack_is_not_named_the_opener_the_field_lead_would_refuse():
    """Validation run 032723 (LeafGreen): the plan said Mary (a Metapod with only Harden) opens and hands over to Keith; the field lead refused Mary
    and Keith opened, so the outcome line read ``deviated``. The decision now only names members the field lead can put in front.
    """

    logged, again, field_lead, plan, fake_context = _run_the_three_readers(
        result(0.2, 0.6), finisher_level=14, trainee_attacks=False
    )
    assert logged is not None and logged.trainee is None and logged.method != "trainee_hands_over"
    assert 3 not in (logged.lead, field_lead, plan.lead)  # the tag-only trainee (slot 3) never leads
    assert (field_lead, plan.lead) == (logged.lead, logged.lead)  # the plan and the executed lead are one decision
    assert fake_context.campaign_trainee_first_rotation is None


def test_the_outcome_line_reports_the_decision_and_whether_the_opener_followed_it():
    from modules.nuzlocke import boss_fight_log

    decision = decide(result(0.2, 0.6), hazard="Pursuit")  # reordered: George should lead
    plan = build_boss_plan(
        "defeat_brock",
        readiness(
            lead(1, "George", result(1.0), result(0.2, 0.7), (True, 1.0)),
            lead(2, "Benjamin", result(1.0), result(1.0), (True, 0.9)),
        ),
        ROSTER,
        PARTY,
        decision,
    )
    boss_fight_log.clear()
    boss_fight_log.note_turn(plan, "Geodude", 12, 3, "Rattata (Rattata)")  # the trainee opened anyway
    boss_fight_log.note_turn(plan, "Geodude", 12, 2, "Benjamin (Squirtle)")
    boss_fight_log.note_turn(plan, "Onix", 14, 2, "Benjamin (Squirtle)")
    records = boss_fight_log.finish(plan)
    text = boss_fight_log.describe(records[0])
    assert (
        "lead=[decided=George trainee=Rattata safe_trainee_line=False method=reordered opened=Rattata (Rattata) verdict=deviated]"
        in text
    )
    assert "lead=" not in boss_fight_log.describe(records[1])


def test_a_party_reordered_after_the_plan_does_not_make_the_followed_lead_read_as_deviated():
    """FireRed smoke run 181100: the decided Rattata was moved from slot 3 to slot 0 and opened, Mankey took over, and the outcome line still read
    ``deviated`` (and a finisher whose slot shifted would have read as not the planned answer): the plan's indices are those of the party before the
    reorder, so the members are matched by species too."""

    from modules.nuzlocke import boss_fight_log

    decision = decide(result(0.2, 0.6))  # hands over: Rattata (slot 3) opens, George (slot 1) takes over
    assert decision.method == "trainee_hands_over" and decision.lead == 3
    plan = build_boss_plan(
        "defeat_brock",
        readiness(
            lead(1, "George", result(1.0), result(0.2, 0.7), (True, 1.0)),
            lead(2, "Benjamin", result(1.0), result(1.0), (True, 0.9)),
        ),
        ROSTER,
        PARTY,
        decision,
    )
    boss_fight_log.clear()
    boss_fight_log.note_turn(plan, "Geodude", 12, 0, "Rattata (Rattata)")  # slot 3 moved to the front
    boss_fight_log.note_turn(plan, "Geodude", 12, 2, "George (Butterfree)")  # the finisher's slot shifted
    boss_fight_log.note_turn(plan, "Onix", 14, 3, "Benjamin (Squirtle)")
    records = boss_fight_log.finish(plan)
    assert "verdict=followed" in records[0]["lead"]
    assert records[0]["verdict"] == "as_planned"


def test_a_different_member_opening_is_still_a_deviation_after_the_species_match_was_added():
    from modules.nuzlocke import boss_fight_log

    decision = decide(result(0.2, 0.6))
    plan = build_boss_plan(
        "defeat_brock",
        readiness(
            lead(1, "George", result(1.0), result(0.2, 0.7), (True, 1.0)),
            lead(2, "Benjamin", result(1.0), result(1.0), (True, 0.9)),
        ),
        ROSTER,
        PARTY,
        decision,
    )
    boss_fight_log.clear()
    boss_fight_log.note_turn(
        plan, "Geodude", 12, 0, "Benjamin (Squirtle)"
    )  # Squirtle opened instead of the decided Rattata
    records = boss_fight_log.finish(plan)
    assert "verdict=deviated" in records[0]["lead"]
