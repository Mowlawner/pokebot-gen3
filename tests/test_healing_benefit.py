"""Opportunistic healing: material benefit scaled by the road ahead, PP in absolute uses, and no unresolved waits."""

from types import SimpleNamespace

from modules.nuzlocke.healing_benefit import (
    MemberSupplies,
    damaging_pp,
    heal_benefit,
    route_difficulty,
)
from modules.nuzlocke.readiness_diagnostics import (
    Availability,
    CampaignReadinessPolicy,
    ReadinessDecision,
    ReadinessReason,
    build_progression_readiness_diagnostic,
)
from modules.nuzlocke.resource_policy import PartyResource, ResourceSnapshot, RouteRecovery


def _full(n=3, pp=(30, 30)):
    return [MemberSupplies(20, 20, *pp) for _ in range(n)]


def test_a_full_or_nearly_full_party_never_benefits():
    for difficulty in (0.0, 0.5, 1.0):
        assert not heal_benefit(_full(), difficulty).should_heal
    nearly = [MemberSupplies(19, 20, 29, 30)] * 3
    assert not heal_benefit(nearly, 1.0).should_heal


def test_the_hp_threshold_falls_as_the_road_gets_harder():
    # 30% of the party's HP is missing (18 of 60), no member under half.
    party = [MemberSupplies(14, 20, 30, 30), MemberSupplies(14, 20, 30, 30), MemberSupplies(14, 20, 30, 30)]
    assert not heal_benefit(party, 0.0).should_heal  # an easy road tolerates it
    assert heal_benefit(party, 1.0).should_heal  # a long, dangerous one does not


def test_a_member_below_half_is_a_benefit_on_its_own():
    party = [MemberSupplies(20, 20, 30, 30), MemberSupplies(9, 20, 30, 30)]
    assert heal_benefit(party, 0.0).should_heal


def test_pp_is_counted_in_absolute_uses_not_percentages():
    # Same 50% of PP on both members, but the member with big pools still carries plenty of uses while the one with a
    # tiny pool is left with 2 uses of its only damaging move.
    plenty = MemberSupplies(20, 20, damaging_pp=40, damaging_pp_max=80)
    dry = MemberSupplies(20, 20, damaging_pp=2, damaging_pp_max=4)
    assert not heal_benefit([plenty, plenty, plenty], 0.5).should_heal
    # Tiny pools cap what a member can carry (4 uses), so three members each 2 uses short are 6 uses short in total: enough
    # on a hard road (threshold 4) but not on a middling one (threshold 8).
    assert heal_benefit([dry, dry, dry], 1.0).should_heal
    assert not heal_benefit([dry, dry, dry], 0.5).should_heal
    low = MemberSupplies(20, 20, damaging_pp=3, damaging_pp_max=35)
    assert heal_benefit([low, low], 0.5).should_heal
    # The same shortfall that is tolerated on an easy road is not on a hard one.
    mild = [MemberSupplies(20, 20, damaging_pp=3, damaging_pp_max=35), MemberSupplies(20, 20, 30, 35)]
    assert not heal_benefit(mild, 0.0).should_heal
    assert heal_benefit(mild, 1.0).should_heal


def test_unobserved_pp_contributes_nothing():
    unknown = [MemberSupplies(20, 20), MemberSupplies(20, 20)]
    assert not heal_benefit(unknown, 1.0).should_heal


def test_difficulty_grows_with_wild_pressure_trainers_and_length():
    easy = route_difficulty(area_top_level=3, party_levels=[10, 10, 8], trainers_ahead=0, route_cost=20)
    hard = route_difficulty(area_top_level=16, party_levels=[10, 10, 8], trainers_ahead=3, route_cost=400)
    assert easy.value < 0.3 < 0.7 < hard.value
    assert route_difficulty(area_top_level=None, party_levels=[]).value == 0.5 * 0.5 + 0.2 * 0.5


def test_damaging_pp_counts_only_damaging_moves():
    def move(power, pp, total):
        return SimpleNamespace(move=SimpleNamespace(base_power=power), pp=pp, total_pp=total)

    pokemon = SimpleNamespace(moves=[move(40, 10, 35), move(0, 5, 40), move(50, 3, 25), None])
    assert damaging_pp(pokemon) == (13, 60)
    assert damaging_pp(SimpleNamespace()) == (None, None)


def _diagnostic(party, *, recovery, difficulty=0.5, trainer=True):
    snapshot = SimpleNamespace(
        party=tuple(
            SimpleNamespace(party_index=i, species="M", current_hp=hp, max_hp=mx, fainted=False, status="none")
            for i, (hp, mx) in enumerate(party)
        ),
        party_available=True,
        player_available=True,
        player=SimpleNamespace(map_group=1, map_number=2, coordinates=(3, 4)),
        game_state=SimpleNamespace(name="OVERWORLD"),
    )
    world = SimpleNamespace(map_id=(1, 2), player_coordinates=(3, 4), objects=())
    return build_progression_readiness_diagnostic(
        snapshot,
        overworld=world,
        overworld_availability=Availability.KNOWN,
        recovery=recovery,
        recovery_availability=Availability.KNOWN,
        trainer_engagement_required=trainer,
        trainer_checkpoint=SimpleNamespace(checkpoint_id="x"),
        trainer_readiness=SimpleNamespace(
            checkpoint_id="x", status=SimpleNamespace(value="ready"), required_hp_ratio=0.3
        ),
        route_difficulty=difficulty,
    )


def test_run_16_state_resolves_instead_of_waiting_forever():
    policy = CampaignReadinessPolicy()
    far = RouteRecovery(center_available=True, distance_to_center=80, safe_to_reach_center=True)
    near = RouteRecovery(center_available=True, distance_to_center=30, safe_to_reach_center=True)
    # Run 16's party (one member at 10/17, a trainer ahead, no route analysis) was an unresolved UNKNOWN that idled the
    # controller. It is not a material benefit on a middling road, so it simply continues.
    result = policy.evaluate(_diagnostic([(35, 35), (10, 17), (17, 17)], recovery=far))
    assert result.decision is ReadinessDecision.CONTINUE
    # A party that does benefit (a member under half) and no Center near: keep going, never UNKNOWN.
    hurt = [(35, 35), (6, 17), (17, 17)]
    result = policy.evaluate(_diagnostic(hurt, recovery=far))
    assert (result.decision, result.reason) == (
        ReadinessDecision.CONTINUE,
        ReadinessReason.OPPORTUNISTIC_ROUTE_UNAVAILABLE,
    )
    # With a Center near, the same party heals before walking on, route object or not.
    result = policy.evaluate(_diagnostic(hurt, recovery=near))
    assert (result.decision, result.reason) == (ReadinessDecision.RECOVER, ReadinessReason.OPPORTUNISTIC_RECOVERY)


def test_a_party_that_does_not_benefit_walks_past_a_near_center():
    near = RouteRecovery(center_available=True, distance_to_center=5, safe_to_reach_center=True)
    result = CampaignReadinessPolicy().evaluate(_diagnostic([(35, 35), (17, 17)], recovery=near, trainer=False))
    assert result.decision is ReadinessDecision.CONTINUE
    assert result.reason is ReadinessReason.PARTY_HEALTHY


def test_a_harder_road_makes_the_same_party_heal():
    near = RouteRecovery(center_available=True, distance_to_center=5, safe_to_reach_center=True)
    party = [(25, 35), (14, 20), (14, 20)]  # about 29% of HP missing, nobody under half
    easy = CampaignReadinessPolicy().evaluate(_diagnostic(party, recovery=near, difficulty=0.0, trainer=False))
    hard = CampaignReadinessPolicy().evaluate(_diagnostic(party, recovery=near, difficulty=1.0, trainer=False))
    assert easy.decision is ReadinessDecision.CONTINUE
    assert hard.decision is ReadinessDecision.RECOVER


def test_pp_from_the_resource_snapshot_drives_the_policy():
    near = RouteRecovery(center_available=True, distance_to_center=5, safe_to_reach_center=True)
    diagnostic = _diagnostic([(35, 35), (17, 17)], recovery=near, difficulty=1.0, trainer=False)
    dry = ResourceSnapshot(
        (
            PartyResource(35, 35, "none", False, 40, 80),
            PartyResource(17, 17, "none", False, 2, 40),
        )
    )
    from dataclasses import replace

    assert CampaignReadinessPolicy().evaluate(diagnostic).decision is ReadinessDecision.CONTINUE
    assert (
        CampaignReadinessPolicy().evaluate(replace(diagnostic, resource_snapshot=dry)).decision
        is ReadinessDecision.RECOVER
    )


def test_explicit_requests_use_the_permissive_end_of_the_scale():
    from modules.nuzlocke.healing_benefit import PERMISSIVE_DIFFICULTY

    party = [(25, 35), (14, 20), (14, 20)]  # about 29% of HP missing
    diagnostic = _diagnostic(party, recovery=None, difficulty=0.0, trainer=False)
    policy = CampaignReadinessPolicy()
    assert not policy.heal_benefit(diagnostic).should_heal  # an easy road tolerates it
    assert policy.heal_benefit(
        diagnostic, difficulty=PERMISSIVE_DIFFICULTY
    ).should_heal  # a requested heal only checks for something to heal
    full = _diagnostic([(35, 35), (20, 20)], recovery=None, difficulty=0.0, trainer=False)
    assert not policy.heal_benefit(full, difficulty=PERMISSIVE_DIFFICULTY).should_heal


def test_supplies_helpers_skip_fainted_and_unusable_members():
    from modules.nuzlocke.healing_benefit import supplies_from_pokemon, supplies_from_resources

    resources = [PartyResource(0, 20, "none", True), PartyResource(10, 20, "none", False, 5, 40)]
    assert supplies_from_resources(resources) == [MemberSupplies(10, 20, 5, 40)]
    egg = SimpleNamespace(is_egg=True, current_hp=1, total_hp=1, moves=[])
    live = SimpleNamespace(is_egg=False, current_hp=7, total_hp=14, moves=[])
    assert supplies_from_pokemon([egg, live]) == [MemberSupplies(7, 14, 0, 0)]


def test_a_trainer_that_needs_preparation_heals_a_party_short_of_pp_when_a_center_is_near():
    # Full HP everywhere, but the members are nearly out of damaging-move uses, a trainer wants PREPARE and the road is hard.
    near = RouteRecovery(center_available=True, distance_to_center=5, safe_to_reach_center=True, route=object())
    diagnostic = _diagnostic([(35, 35), (17, 17)], recovery=near, difficulty=1.0, trainer=True)
    diagnostic = replace_prepare(diagnostic)
    dry = ResourceSnapshot((PartyResource(35, 35, "none", False, 2, 60), PartyResource(17, 17, "none", False, 1, 40)))
    from dataclasses import replace

    result = CampaignReadinessPolicy().evaluate(replace(diagnostic, resource_snapshot=dry))
    assert (result.decision, result.reason) == (ReadinessDecision.RECOVER, ReadinessReason.OPPORTUNISTIC_RECOVERY)
    result = CampaignReadinessPolicy().evaluate(diagnostic)
    assert result.decision is ReadinessDecision.PREPARE


def replace_prepare(diagnostic):
    from dataclasses import replace

    readiness = SimpleNamespace(
        checkpoint_id="x", status=SimpleNamespace(value="prepare"), required_hp_ratio=0.3, roster_action=None
    )
    return replace(diagnostic, trainer_readiness=readiness)


def test_the_benefit_line_is_logged_once_per_change_of_verdict_not_per_evaluation(capsys):
    import modules.nuzlocke.readiness_diagnostics as diagnostics

    lines = []
    diagnostics._last_heal_benefit_signature = None
    policy = CampaignReadinessPolicy()
    near = RouteRecovery(center_available=True, distance_to_center=5, safe_to_reach_center=True)
    with patch_print(lines):
        for hp in (
            20,
            19,
            18,
            17,
            16,
        ):  # the missing-HP numbers change every evaluation; the verdict flips once, at 16/20 (10%)
            policy.heal_benefit(_diagnostic([(hp, 20), (20, 20)], recovery=near, difficulty=1.0, trainer=False))
        policy.heal_benefit(_diagnostic([(20, 20), (20, 20)], recovery=near, difficulty=1.0, trainer=False))
    # not-needed (20..17), needed (16), not-needed again (full): three lines for six evaluations, not one per evaluation
    assert [("heal=True" in line) for line in lines] == [False, True, False]


def patch_print(lines):
    from unittest.mock import patch

    return patch(
        "modules.nuzlocke.readiness_diagnostics.print_always",
        lambda message: lines.append(message() if callable(message) else message),
    )


def test_alternating_callers_at_different_difficulties_do_not_make_the_line_flip_every_call():
    import modules.nuzlocke.readiness_diagnostics as diagnostics

    lines = []
    diagnostics._last_heal_benefit_signature = None
    policy = CampaignReadinessPolicy()
    near = RouteRecovery(center_available=True, distance_to_center=5, safe_to_reach_center=True)
    party = [(25, 35), (14, 20), (14, 20)]  # about 29% of HP missing: tolerated on an easy road, healed on a hard one
    with patch_print(lines):
        for _ in range(20):  # the real caller (easy road) and the permissive caller interleave, as in run 19
            policy.heal_benefit(_diagnostic(party, recovery=near, difficulty=0.0, trainer=False))
            policy.heal_benefit(_diagnostic(party, recovery=near, difficulty=1.0, trainer=False))
    assert len(lines) == 2


def test_a_capture_hunt_does_not_tolerate_the_travel_party_of_run_143050():
    """Route 104, Taillow: 10/19, 23/23, 11/17, 9/15 (72% overall, worst member 53%). The road's difficulty (0.25) called that "close enough to full"."""

    from types import SimpleNamespace

    from modules.modes.campaign import _route_difficulty_for_readiness
    from modules.nuzlocke.healing_benefit import PERMISSIVE_DIFFICULTY, MemberSupplies, heal_benefit

    party = [MemberSupplies(10, 19), MemberSupplies(23, 23), MemberSupplies(11, 17), MemberSupplies(9, 15)]
    assert heal_benefit(party, 0.25).should_heal is False  # what the run did
    hunt = SimpleNamespace(objective_id="obtain_encounter:0:19")
    difficulty = _route_difficulty_for_readiness(hunt, None, False)
    assert difficulty == PERMISSIVE_DIFFICULTY
    assert heal_benefit(party, difficulty).should_heal is True
    # a party within ten percent of full is not sent to a Center for a scratch
    assert (
        heal_benefit([MemberSupplies(18, 19), MemberSupplies(23, 23), MemberSupplies(16, 17)], difficulty).should_heal
        is False
    )
