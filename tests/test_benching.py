"""Over-cap Pokémon are benched, not a violation (owner, 2026-11-30)."""

from types import SimpleNamespace

from modules.nuzlocke.benching import has_usable_member, is_over_cap, over_cap_indices, roster_facts


def mon(level, hp=20, egg=False):
    return SimpleNamespace(level=level, current_hp=hp, is_egg=egg)


def test_only_a_non_egg_member_above_the_cap_is_over_it():
    assert is_over_cap(mon(16), 15) and not is_over_cap(mon(15), 15) and not is_over_cap(mon(16, egg=True), 15)
    assert not is_over_cap(mon(99), None)  # no cap: nobody is benched
    assert not is_over_cap(SimpleNamespace(level=None), 15)  # an unreadable level is not guessed over


def test_the_over_cap_positions_are_reported():
    assert over_cap_indices([mon(10), mon(16), mon(15), mon(17)], 15) == (1, 3)


def test_a_benched_active_member_with_a_usable_bench_is_not_forced():
    facts = roster_facts([mon(16), mon(10), mon(12)], active_index=0, cap=15)
    assert facts.benched == frozenset({0}) and facts.active_benched and facts.usable_bench and not facts.forced


def test_when_only_benched_members_are_alive_the_roster_is_forced():
    facts = roster_facts([mon(16), mon(10, hp=0), mon(17)], active_index=0, cap=15)
    assert facts.forced and facts.benched == frozenset({0, 2})


def test_a_fainted_or_dead_member_is_not_usable():
    party = [mon(16), mon(10), mon(12)]
    assert roster_facts(party, 0, 15, is_dead=lambda p: p.level == 10).usable_bench  # the level-12 member remains
    assert roster_facts(party, 0, 15, is_dead=lambda p: p.level <= 12).forced


def test_a_usable_active_member_means_nothing_is_forced_even_with_no_bench():
    facts = roster_facts([mon(14), mon(16)], active_index=0, cap=15)
    assert not facts.forced and not facts.active_benched and not facts.usable_bench


def test_a_boss_has_a_usable_member_when_anyone_not_dead_is_at_or_under_the_cap():
    party = [mon(16), mon(14, hp=0)]
    assert has_usable_member(party, 15)  # health is restored by a Center
    assert not has_usable_member([mon(16), mon(17)], 15)
    assert not has_usable_member(party, 15, is_dead=lambda p: p.level == 14)


def test_a_member_above_the_cap_is_never_a_training_partner():
    from unittest.mock import patch

    from modules.nuzlocke.training_targets import training_partners

    trainee, benched, fine = mon(9), mon(16), mon(14)
    with patch("modules.nuzlocke.benching.active_level_cap", return_value=15):
        partners = training_partners(trainee, [trainee, benched, fine], {}, identity_of=lambda pokemon: id(pokemon))
    assert benched not in partners and fine in partners


def test_a_member_above_the_cap_is_not_an_eligible_tag_or_rotation_candidate():
    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.battle_strategies import nuzlocke_level_balancing as nlb

    runtime = SimpleNamespace(rules_projection=SimpleNamespace(state=SimpleNamespace(dead_pokemon=())))
    with (
        patch.object(nlb.context, "nuzlocke_runtime", runtime, create=True),
        patch("modules.nuzlocke.benching.active_level_cap", return_value=15),
        patch.object(nlb.PokemonIdentity, "from_pokemon", return_value=None),
    ):
        assert nlb._is_eligible_pokemon(mon(14)) is True
        assert nlb._is_eligible_pokemon(mon(16)) is False


# -- the PC side: boxed, not dead, withdrawn when the cap allows -----------------------------------------------------------------


def test_over_cap_members_are_boxed_only_while_a_usable_member_stays_in_the_party():
    from modules.nuzlocke.resource_runtime import members_to_bench

    over, fine, hurt = mon(16), mon(12), mon(14, hp=0)
    assert members_to_bench([over, fine], 15) == [over]
    assert members_to_bench([over, hurt], 15) == []  # nobody usable would stay: the party is never emptied
    assert (
        members_to_bench([over, fine], 15, is_dead=lambda p: p is fine) == []
    )  # a dead member does not count as staying
    assert members_to_bench([over, fine], None) == []  # no cap, nobody benched


def test_a_fainted_over_cap_member_is_left_to_the_graveyard_routine_not_the_bench_box():
    from modules.nuzlocke.resource_runtime import members_to_bench

    assert members_to_bench([mon(16, hp=0), mon(12)], 15) == []


def test_boxed_members_come_back_when_the_cap_allows_them_highest_level_first_and_only_as_far_as_the_party_has_room():
    from modules.nuzlocke.resource_runtime import members_to_unbench

    low, mid, high, still_over = mon(11), mon(14), mon(15), mon(18)
    boxed = [low, mid, still_over, high]
    assert members_to_unbench(boxed, party_size=4, cap=15) == [high, mid]
    assert members_to_unbench(boxed, party_size=6, cap=15) == []
    assert members_to_unbench(boxed, party_size=3, cap=None) == [still_over, high, mid]  # no cap: nobody is over it
    assert members_to_unbench(boxed, party_size=3, cap=15, is_dead=lambda p: p is high) == [mid, low]


def test_the_bench_box_is_never_a_capture_box_and_is_not_the_graveyard():
    from modules.nuzlocke.resource_runtime import BENCHED_POKEMON_BOX, FAINTED_POKEMON_BOX, _safe_capture_box_index

    assert BENCHED_POKEMON_BOX != FAINTED_POKEMON_BOX
    boxes = [SimpleNamespace(first_empty_slot_index=0) for _ in range(14)]
    for blocked in (BENCHED_POKEMON_BOX, FAINTED_POKEMON_BOX):
        storage = SimpleNamespace(active_box_index=blocked, boxes=boxes)
        assert _safe_capture_box_index(storage) not in (BENCHED_POKEMON_BOX, FAINTED_POKEMON_BOX)
    only_record_boxes_have_room = [
        SimpleNamespace(first_empty_slot_index=0 if i in (12, 13) else None) for i in range(14)
    ]
    assert _safe_capture_box_index(SimpleNamespace(active_box_index=12, boxes=only_record_boxes_have_room)) is None


def _fake_storage(benched_members=(), active_box=3):
    boxes = []
    for number in range(14):
        slots = [SimpleNamespace(pokemon=None, slot_index=index) for index in range(30)]
        if number == 12:
            for slot, member in zip(slots, benched_members):
                slot.pokemon = member
        boxes.append(SimpleNamespace(number=number, slots=slots, first_empty_slot_index=0))
    return SimpleNamespace(boxes=boxes, active_box_index=active_box)


def _run_bench_routine(party, storage, cap):
    from unittest.mock import patch

    from modules.nuzlocke import resource_runtime as rr

    captured = {}

    def fake_interact(actions):
        captured["actions"] = list(actions)
        return iter(())

    with (
        patch.object(rr, "get_pokemon_storage", return_value=storage),
        patch.object(rr, "get_party", return_value=party),
        patch("modules.nuzlocke.benching.active_level_cap", return_value=cap),
        patch("modules.nuzlocke.benching.nuzlocke_dead", return_value=False),
        patch.object(rr, "_reach_center_pc_for_action", return_value=iter(())),
        patch.object(rr, "interact_with_pc", fake_interact),
        patch.object(rr.PokemonIdentity, "from_pokemon", side_effect=lambda pokemon: id(pokemon)),
    ):
        list(rr._bench_party_at_current_location())
    return captured.get("actions")


def test_the_bench_routine_boxes_an_over_cap_member_in_the_bench_box_never_the_graveyard():
    from modules.modes.util.pc_interaction import PCStorageActionType
    from modules.nuzlocke.resource_runtime import BENCHED_POKEMON_BOX, FAINTED_POKEMON_BOX

    over, fine = mon(16), mon(12)
    actions = _run_bench_routine([over, fine], _fake_storage(), cap=15)
    deposits = [a for a in actions if a.action is PCStorageActionType.Deposit]
    assert [(a.pokemon, a.target_box) for a in deposits] == [(over, BENCHED_POKEMON_BOX)]
    assert all(a.target_box != FAINTED_POKEMON_BOX for a in actions)
    assert any(
        a.action is PCStorageActionType.Select and a.target_box == 3 for a in actions
    )  # the capture box is restored


def test_the_bench_routine_takes_a_boxed_member_back_once_the_cap_allows_it():
    from modules.modes.util.pc_interaction import PCStorageActionType

    boxed = mon(16)
    actions = _run_bench_routine([mon(12)], _fake_storage([boxed]), cap=None)  # beating the boss left no active cap
    withdrawals = [a for a in actions if a.action is PCStorageActionType.Withdraw]
    assert [a.pokemon for a in withdrawals] == [boxed]
    assert _run_bench_routine([mon(12)], _fake_storage([boxed]), cap=15) is None  # still over the cap: left where it is


def test_the_bench_routine_does_nothing_when_there_is_nothing_to_move():
    assert _run_bench_routine([mon(12), mon(13)], _fake_storage(), cap=15) is None


def test_a_boxed_member_above_the_cap_is_not_a_readiness_candidate_but_one_at_the_cap_is():
    from unittest.mock import patch

    from modules import trainer_readiness as tr

    storage = SimpleNamespace(
        boxes=[
            SimpleNamespace(
                number=12,
                slots=[SimpleNamespace(pokemon=mon(14), slot_index=0), SimpleNamespace(pokemon=mon(16), slot_index=1)],
            )
        ]
    )
    fake = lambda pokemon, index: SimpleNamespace(
        current_hp=10, moves=(1,), level=pokemon.level, party_index=index
    )  # noqa: E731
    with patch.object(tr, "_party_member_from_live", fake), patch(
        "modules.nuzlocke.benching.active_level_cap", return_value=15
    ):
        assert [member.level for member in tr.live_storage_readiness_members(storage)] == [14]
    with patch.object(tr, "_party_member_from_live", fake), patch(
        "modules.nuzlocke.benching.active_level_cap", return_value=None
    ):
        assert [member.level for member in tr.live_storage_readiness_members(storage)] == [
            14,
            16,
        ]  # no cap: nobody is benched


def test_a_double_battle_switch_in_that_would_pass_the_cap_ranks_below_an_equally_safe_one_that_would_not():
    from modules.battle_double_planner import DoubleSwitch, plan_double_battle
    from tests.test_battle_double_planner import TACKLE, POUND, SCRATCH, _mon, _table

    left = _mon("Left", 6, 50, [TACKLE])
    right = _mon("Right", 40, 45, [POUND])
    foe_a = _mon("A", 60, 60, [SCRATCH])
    foe_b = _mon("B", 60, 60, [SCRATCH])
    near_cap = _mon("NearCap", 40, 20, [TACKLE])
    roomy = _mon("Roomy", 40, 20, [TACKLE])
    entries = {
        (foe, "Scratch", target): (5, 6) for foe in ("A", "B") for target in ("Left", "Right", "NearCap", "Roomy")
    }
    entries.update(
        {(mine, move, foe): (3, 4) for mine, move in (("Left", "Tackle"), ("Right", "Pound")) for foe in ("A", "B")}
    )

    def plan(risky):
        return plan_double_battle(
            {0: left, 1: right},
            {"left": foe_a, "right": foe_b},
            bench=[(2, near_cap), (3, roomy)],
            damage=_table(entries),
            risky=risky,
        )

    without = plan(None)
    assert (
        isinstance(without.actions[0], DoubleSwitch) and without.actions[0].party_index == 2
    )  # the ordinary tie-break: the lower slot
    with_cost = plan(lambda pokemon: pokemon.name == "NearCap")
    assert (
        isinstance(with_cost.actions[0], DoubleSwitch) and with_cost.actions[0].party_index == 3
    )  # the member with room takes the hit
    only_risky = plan_double_battle(
        {0: left, 1: right},
        {"left": foe_a, "right": foe_b},
        bench=[(2, near_cap)],
        damage=_table(entries),
        risky=lambda pokemon: True,
    )
    assert (
        only_risky.ok and only_risky.actions[0].party_index == 2
    )  # a preference, not a veto: with no alternative the switch still happens


def test_the_double_planner_overshoot_predicate_compares_cap_room_with_half_the_largest_reward():
    from unittest.mock import patch

    from modules.battle_strategies.campaign import CampaignExpectiminimaxStrategy as Strategy
    from modules.battle_strategies import nuzlocke_level_balancing as nlb

    foes = {"left": object(), "right": object()}
    with (
        patch.object(nlb, "_active_level_cap", return_value=15),
        patch.object(nlb, "_encounter_experience_reward", side_effect=[40, 60]),
        patch("modules.nuzlocke.level_cap.experience_remaining_in_cap", side_effect=lambda pokemon, cap: pokemon.room),
    ):
        risky = Strategy._cap_overshoot_predicate(SimpleNamespace(), foes)
        assert risky(SimpleNamespace(room=29)) is True and risky(SimpleNamespace(room=30)) is False  # share = 60 // 2
    with patch.object(nlb, "_active_level_cap", return_value=None):
        assert Strategy._cap_overshoot_predicate(SimpleNamespace(), foes) is None  # no cap: no preference


# -- the cap is about who ENTERS a fight (owner, 2026-11-30) --------------------------------------------------------------------


def test_a_member_that_levels_up_mid_fight_stays_usable_and_one_that_entered_over_the_cap_stays_benched():
    """Run 73: Arturo reached L16 by knocking out Roxanne's first Geodude and was benched for the rest of her fight."""

    entered_over, leveled_mid_fight, other = mon(16), mon(16), mon(12)  # levels as they are NOW, after the level-up
    party = [leveled_mid_fight, other, entered_over]
    ids = {id(leveled_mid_fight): "arturo", id(other): "other", id(entered_over): "dennis"}
    facts = roster_facts(
        party,
        active_index=0,
        cap=15,
        benched_identities=frozenset({"dennis"}),
        identity_of=lambda pokemon: ids[id(pokemon)],
    )
    assert facts.benched == frozenset({2})  # only the one that entered over the cap
    assert not facts.active_benched and facts.usable_bench and not facts.forced
    # Without the snapshot the live levels would have benched the member that just leveled up (the old behaviour).
    assert roster_facts(party, 0, 15).active_benched


def test_the_battle_roster_is_taken_when_a_battle_begins_and_dropped_when_it_ends():
    from unittest.mock import patch

    from modules.context import context
    from modules.nuzlocke import benching

    a, b = mon(16), mon(12)
    with (
        patch("modules.pokemon_party.get_party", return_value=[a, b]),
        patch(
            "modules.nuzlocke.identity.PokemonIdentity.from_pokemon",
            side_effect=lambda pokemon: "A" if pokemon is a else "B",
        ),
        patch.object(benching, "active_level_cap", return_value=15),
        patch.object(benching, "nuzlocke_dead", return_value=False),
    ):
        benching.begin_battle_roster()
        assert context.battle_benched_identities == frozenset({"A"})
        a.level = 17  # keeps its place in the snapshot however its level changes
        b.level = 16  # levels up mid-fight: not benched
        facts = benching.live_roster_facts([a, b], active_index=1)
        assert facts.benched == frozenset({0}) and not facts.active_benched
        benching.end_battle_roster()
        assert context.battle_benched_identities is None
        assert benching.live_roster_facts([a, b], active_index=1).benched == frozenset(
            {0, 1}
        )  # outside a battle the live levels decide
