from types import SimpleNamespace

from modules.nuzlocke.training_maps import (
    choose_training_map_options,
    expected_wild_exp,
    nearby_encounter_maps,
    rank_training_maps,
)
from modules.pokemon import get_species_by_name
from modules.trainer_readiness import _trainer_battler


def table(*entries):
    return tuple(
        SimpleNamespace(species=get_species_by_name(name), min_level=lo, max_level=hi, encounter_rate=rate)
        for name, lo, hi, rate in entries
    )


def torchic():
    battler = _trainer_battler("Torchic", 5)
    return SimpleNamespace(
        species=battler.species,
        level=5,
        stats=battler.stats,
        ability=None,
        current_hp=3,
        total_hp=battler.stats.hp,  # badly hurt now: viability uses full HP
    )


SAFE_EASY = table(("Wurmple", 2, 3, 50), ("Zigzagoon", 2, 3, 50))
SAFE_RICH = table(("Wurmple", 3, 4, 50), ("Zigzagoon", 4, 4, 50))
TOO_STRONG = table(("Wingull", 14, 16, 100))


def test_unsafe_maps_are_excluded_and_the_richest_safe_map_wins():
    ranked = rank_training_maps(
        torchic(),
        [((0, 1), 10, SAFE_EASY), ((0, 2), 30, SAFE_RICH), ((0, 3), 5, TOO_STRONG)],
    )
    assert [option.map_id for option in ranked] == [(0, 2), (0, 1)]
    assert all(option.map_id != (0, 3) for option in ranked)


def test_equal_experience_prefers_the_nearer_map():
    ranked = rank_training_maps(torchic(), [((0, 1), 40, SAFE_EASY), ((0, 2), 10, SAFE_EASY)])
    assert [option.map_id for option in ranked] == [(0, 2), (0, 1)]


def test_exclude_and_empty_tables_are_skipped():
    ranked = rank_training_maps(torchic(), [((0, 1), 10, SAFE_EASY), ((0, 2), 10, ())], exclude={(0, 1)})
    assert ranked == ()


def test_current_hp_does_not_make_a_map_unviable():
    # The trainee is at 3 HP right now; viability is judged at full HP.
    assert rank_training_maps(torchic(), [((0, 1), 10, SAFE_EASY)])


def test_expected_exp_is_weighted_by_encounter_rate():
    heavy_low = table(("Wurmple", 2, 2, 90), ("Zigzagoon", 10, 10, 10))
    flat = table(("Wurmple", 2, 2, 50), ("Zigzagoon", 10, 10, 50))
    assert expected_wild_exp(heavy_low) < expected_wild_exp(flat)
    assert expected_wild_exp(()) == 0.0


class FakeGraph:
    def __init__(self, costs):
        self.costs = costs

    def map_costs(self, source):
        return self.costs


def test_nearby_maps_respect_the_cost_horizon_and_need_encounters():
    graph = FakeGraph((((0, 1), 0), ((0, 2), 20), ((0, 3), 500), ((0, 4), 30)))
    tables = {(0, 2): SAFE_EASY, (0, 3): SAFE_EASY, (0, 4): ()}
    found = nearby_encounter_maps(
        (0, 1), graph=graph, encounters_for=lambda m: tables.get(m, ()), walkable_check=lambda m: True
    )
    assert [item[0] for item in found] == [(0, 2)]


def test_choose_options_returns_at_most_three():
    graph = FakeGraph(tuple(((0, n), n) for n in range(2, 9)))
    options = choose_training_map_options(
        torchic(), (0, 1), graph=graph, encounters_for=lambda m: SAFE_EASY, walkable_check=lambda m: True
    )
    assert len(options) == 3


def test_a_map_with_a_table_but_no_walkable_encounter_tiles_is_not_offered():
    # Live run 15 offered (24, 106): it lists land encounters but has no grass to stand on.
    graph = FakeGraph((((0, 1), 0), ((0, 2), 20), ((0, 3), 25)))
    found = nearby_encounter_maps(
        (0, 1), graph=graph, encounters_for=lambda m: SAFE_EASY, walkable_check=lambda m: m != (0, 2)
    )
    assert [item[0] for item in found] == [(0, 3)]


def test_a_map_the_campaign_cannot_reach_now_is_not_offered():
    # Live run 24: Petalburg Woods had a table and tiles, and the ROM graph connected it, but Oldale's west
    # exit was still blocked and Calvin was uncleared, so the bot walked into the gate repeatedly.
    graph = FakeGraph((((0, 1), 0), ((0, 2), 20), ((24, 11), 50)))
    found = nearby_encounter_maps(
        (0, 1),
        graph=graph,
        encounters_for=lambda m: SAFE_EASY,
        walkable_check=lambda m: True,
        reachable_check=lambda m: m != (24, 11),
    )
    assert [item[0] for item in found] == [(0, 2)]


def test_the_runtime_reachability_check_fails_closed_when_it_cannot_assess(monkeypatch):
    from modules.nuzlocke import campaign_reachability, resource_runtime

    def unavailable(*args, **kwargs):
        raise RuntimeError("no campaign state")

    monkeypatch.setattr(campaign_reachability, "assess_campaign_reachability", unavailable)
    assert resource_runtime._campaign_can_reach_now((24, 11)) is False


def test_the_runtime_reachability_check_follows_the_campaign_reachability_status(monkeypatch):
    from modules.nuzlocke import campaign_controller, campaign_reachability, resource_runtime
    from modules.nuzlocke.campaign_reachability import CampaignReachability, CampaignReachabilityStatus

    monkeypatch.setattr(campaign_controller, "runtime_campaign_state", lambda: object())

    def assess(state, destination, **kwargs):
        status = (
            CampaignReachabilityStatus.REACHABLE_NOW
            if destination == (0, 16)
            else CampaignReachabilityStatus.REACHABLE_AFTER_PREPARATION
        )
        return CampaignReachability(destination, status)

    monkeypatch.setattr(campaign_reachability, "assess_campaign_reachability", assess)
    assert resource_runtime._campaign_can_reach_now((0, 16)) is True
    assert resource_runtime._campaign_can_reach_now((24, 11)) is False


def _strong_partner():
    battler = _trainer_battler("Mudkip", 16)
    return SimpleNamespace(
        species=battler.species,
        level=16,
        stats=battler.stats,
        ability=None,
        current_hp=battler.stats.hp,
        total_hp=battler.stats.hp,
    )


def test_a_map_only_a_partner_can_survive_qualifies_as_partner_led():
    assert rank_training_maps(torchic(), [((0, 3), 10, TOO_STRONG)]) == ()
    ranked = rank_training_maps(torchic(), [((0, 3), 10, TOO_STRONG)], partners=[_strong_partner()])
    assert [option.map_id for option in ranked] == [(0, 3)]
    assert ranked[0].partner_led
    assert ranked[0].reason.startswith("partner-led:")


def test_a_map_the_trainee_survives_is_not_marked_partner_led():
    ranked = rank_training_maps(torchic(), [((0, 1), 10, SAFE_EASY)], partners=[_strong_partner()])
    assert not ranked[0].partner_led


def test_proximity_competes_with_richness():
    # A slightly richer map far away loses to an almost-as-good map next door.
    ranked = rank_training_maps(torchic(), [((0, 1), 150, SAFE_RICH), ((0, 2), 5, SAFE_EASY)])
    assert [option.map_id for option in ranked] == [(0, 2), (0, 1)]


def test_a_partner_led_map_full_of_trapping_species_is_dropped_before_any_is_on_the_field():
    from modules.nuzlocke.training_maps import swap_hazard_fraction

    trappers = table(("Trapinch", 14, 16, 100))
    assert swap_hazard_fraction(torchic(), trappers) == 1.0
    assert rank_training_maps(torchic(), [((0, 3), 10, trappers)], partners=[_strong_partner()]) == ()


def test_hazard_species_discount_a_partner_led_map_without_dropping_it():
    mixed = table(("Trapinch", 14, 16, 20), ("Wingull", 14, 16, 80))
    ranked = rank_training_maps(torchic(), [((0, 3), 10, mixed)], partners=[_strong_partner()])
    assert ranked and ranked[0].partner_led
    assert 0.0 < ranked[0].swap_hazard_fraction < 0.5
    assert ranked[0].score < ranked[0].expected_exp / (ranked[0].route_cost + 40)


def test_a_map_on_the_way_wins_when_the_richer_planned_map_is_not_worth_the_walk():
    from modules.nuzlocke.training_maps import choose_approach_training_map

    tables = {(0, 1): SAFE_EASY, (0, 2): SAFE_RICH, (0, 3): SAFE_RICH}
    option = choose_approach_training_map(
        torchic(),
        (0, 3),
        [(0, 1), (0, 2), (0, 3)],
        {(0, 1): 0, (0, 2): 6, (0, 3): 150},
        encounters_for=lambda map_id: tables[map_id],
        walkable_check=lambda map_id: True,
    )
    assert option is not None and option.map_id == (0, 2)


def test_the_planned_map_is_kept_when_it_is_the_best_place_to_train():
    from modules.nuzlocke.training_maps import choose_approach_training_map

    tables = {(0, 1): SAFE_EASY, (0, 2): SAFE_RICH}
    assert (
        choose_approach_training_map(
            torchic(),
            (0, 2),
            [(0, 1), (0, 2)],
            {(0, 1): 0, (0, 2): 5},
            encounters_for=lambda map_id: tables[map_id],
            walkable_check=lambda map_id: True,
        )
        is None
    )


def test_approach_maps_must_be_walkable_reachable_and_safe_for_the_trainee():
    from modules.nuzlocke.training_maps import choose_approach_training_map

    tables = {(0, 1): SAFE_RICH, (0, 2): TOO_STRONG, (0, 3): SAFE_EASY}
    common = dict(encounters_for=lambda map_id: tables[map_id])
    route = [(0, 1), (0, 2), (0, 3)]
    costs = {(0, 1): 0, (0, 2): 3, (0, 3): 20}
    assert (
        choose_approach_training_map(
            torchic(), (0, 3), route, costs, walkable_check=lambda map_id: map_id != (0, 1), **common
        )
        is None
    )  # (0,1) has no standing room, (0,2) is too strong
    assert (
        choose_approach_training_map(
            torchic(),
            (0, 3),
            route,
            costs,
            walkable_check=lambda map_id: True,
            reachable_check=lambda map_id: map_id != (0, 1),
            **common
        )
        is None
    )  # (0,1) is not reachable now


def test_whether_a_map_has_encounter_tiles_is_read_once_per_map(monkeypatch):
    from types import SimpleNamespace

    from modules import map as map_module
    from modules.nuzlocke import training_maps

    training_maps.clear_encounter_tiles_cache()
    reads = []
    monkeypatch.setattr(map_module, "get_map_data", lambda map_id, position: reads.append(map_id) or map_id)
    monkeypatch.setattr(
        map_module,
        "get_map_all_tiles",
        lambda data: [SimpleNamespace(has_encounters=data == (0, 17)), SimpleNamespace(has_encounters=False)],
    )
    try:
        assert training_maps.has_encounter_tiles((0, 17)) is True
        assert training_maps.has_encounter_tiles((0, 17)) is True
        assert training_maps.has_encounter_tiles((0, 18)) is False
        assert training_maps.has_encounter_tiles((0, 18)) is False
        assert reads == [(0, 17), (0, 18)]  # each map's tiles were read once
    finally:
        training_maps.clear_encounter_tiles_cache()


def test_a_map_that_cannot_be_read_is_not_remembered_as_having_no_encounters(monkeypatch):
    from modules import map as map_module
    from modules.nuzlocke import training_maps

    training_maps.clear_encounter_tiles_cache()
    monkeypatch.setattr(
        map_module, "get_map_data", lambda map_id, position: (_ for _ in ()).throw(RuntimeError("not loaded"))
    )
    try:
        assert training_maps.has_encounter_tiles((0, 17)) is False
        assert (0, 17) not in training_maps._encounter_tiles_cache
    finally:
        training_maps.clear_encounter_tiles_cache()


# --- maps near where the bot stands, and finish-based viability (owner's option 2, 2026-11-19) --------------------------------


class WorldGraph:
    """``map_costs(origin)`` for a tiny world: Woods - Route 104 - Petalburg - Route 102 - Oldale - Route 101."""

    COSTS = {
        (24, 11): {(24, 11): 0, (0, 19): 30, (0, 0): 60, (0, 17): 100, (0, 10): 130, (0, 16): 170},
        (0, 16): {(0, 16): 0, (0, 10): 20, (0, 17): 50, (0, 0): 110, (0, 19): 150, (24, 11): 170},
    }

    def map_costs(self, origin):
        return self.COSTS[origin].items()


def species_table(species_level):
    from types import SimpleNamespace

    from modules.pokemon import get_species_by_name

    return tuple(
        SimpleNamespace(species=get_species_by_name(name), min_level=level, max_level=level, encounter_rate=10)
        for name, level in species_level
    )


def test_maps_near_every_origin_are_offered_with_their_lowest_cost_and_the_bots_own_map_counts(monkeypatch):
    from modules.nuzlocke import training_maps

    tables = {
        (0, 16): species_table([("Wurmple", 3)]),
        (0, 17): species_table([("Lotad", 3)]),
        (0, 19): species_table([("Taillow", 5)]),
    }
    found = training_maps.nearby_encounter_maps_from(
        ((24, 11), (0, 16)),
        include_origin_of=((0, 16),),
        graph=WorldGraph(),
        encounters_for=lambda map_id: tables.get(map_id, ()),
        walkable_check=lambda map_id: True,
        max_route_cost=160,
    )
    by_map = {map_id: cost for map_id, cost, _ in found}
    assert by_map[(0, 16)] == 0  # the map the bot stands on, which its own origin search would have skipped
    assert by_map[(0, 17)] == 50  # the lower of 100 (from the Woods) and 50 (from Route 101)
    assert by_map[(0, 19)] == 30
    assert (
        24,
        11,
    ) not in by_map  # the objective's own map has no table here, and an origin is only offered when asked for


def test_the_objectives_own_map_is_still_not_a_candidate_for_its_own_preparation():
    from modules.nuzlocke import training_maps

    found = training_maps.nearby_encounter_maps_from(
        ((24, 11),),
        graph=WorldGraph(),
        encounters_for=lambda map_id: species_table([("Wurmple", 3)]),
        walkable_check=lambda map_id: True,
    )
    assert (24, 11) not in {map_id for map_id, _, _ in found}


def test_the_preparation_plan_asks_for_maps_near_the_current_map_only_when_it_is_given():
    from modules.nuzlocke.capture_preparation import plan_capture_preparation

    seen = []

    def options(trainee, target_map, **keywords):
        seen.append(keywords)
        return ()

    party = [
        SimpleNamespace(level=5, current_hp=10, is_egg=False, total_exp=1),
        SimpleNamespace(level=3, current_hp=10, is_egg=False, total_exp=1),
    ]
    common = dict(
        options_fn=options, ceiling_fn=lambda facts: 9, reachable_check=lambda m: True, level_cap_fn=lambda: 15
    )
    plan_capture_preparation("obtain_encounter:24:11", party, None, **common)
    plan_capture_preparation("obtain_encounter:24:11", party, None, current_map=(0, 16), **common)
    assert "also_from" not in seen[0] and seen[1]["also_from"] == ((0, 16),)


def test_a_map_the_trainee_survives_but_cannot_finish_is_partner_led_when_a_partner_can_finish_it():
    """Survive-only viability called a Lv3 Wingull independent on Route 102; the live decision flees most of those fights."""

    from modules.nuzlocke import training_maps
    from modules.trainer_readiness import _neutral_stats
    from modules.pokemon import get_move_by_name, get_species_by_name

    def member(name, level, moves):
        species = get_species_by_name(name)
        stats = _neutral_stats(species, level)
        return SimpleNamespace(
            species=species,
            level=level,
            stats=stats,
            nickname=name,
            total_hp=stats.hp,
            current_hp=stats.hp,
            ability=None,
            moves=tuple(SimpleNamespace(move=get_move_by_name(m), pp=20) for m in moves),
        )

    route_102 = species_table([("Lotad", 3), ("Poochyena", 3), ("Wurmple", 3), ("Wurmple", 4), ("Zigzagoon", 4)])
    wingull = member("Wingull", 3, ("Growl", "Water Gun"))
    carry = member("Treecko", 9, ("Pound", "Leer", "Absorb"))
    options = training_maps.rank_training_maps(wingull, [((0, 17), 50, route_102)], partners=[carry])
    assert len(options) == 1 and options[0].partner_led is True
    solo = training_maps.rank_training_maps(carry, [((0, 17), 50, route_102)], partners=[])
    assert len(solo) == 1 and solo[0].partner_led is False


def test_a_map_with_trainers_outscores_bare_grass_of_equal_wild_value():
    supply = {(0, 1): 0.0, (0, 2): 150.0}
    ranked = rank_training_maps(
        torchic(),
        [((0, 1), 10, SAFE_EASY), ((0, 2), 10, SAFE_EASY)],
        trainer_exp_for=lambda map_id, level: supply[map_id],
    )
    assert [option.map_id for option in ranked] == [(0, 2), (0, 1)]
    assert ranked[0].trainer_exp == 150.0


def test_trainer_experience_is_a_bonus_not_a_reason_for_a_long_detour():
    ranked = rank_training_maps(
        torchic(),
        [((0, 1), 5, SAFE_RICH), ((0, 2), 150, SAFE_RICH)],
        trainer_exp_for=lambda map_id, level: 60.0 if map_id == (0, 2) else 0.0,
    )
    assert ranked[0].map_id == (0, 1)


def test_trainer_exp_supply_counts_level_appropriate_trainers_only():
    from types import SimpleNamespace

    from modules.nuzlocke.training_maps import trainer_exp_supply

    def trainer(*party, gym=False):
        return SimpleNamespace(
            party=tuple(SimpleNamespace(species=name, level=level) for name, level in party), gym_trainer=gym
        )

    species = {"Weedle": 52, "Caterpie": 53, "Onix": 108}
    checkpoints = (
        trainer(("Weedle", 6), ("Caterpie", 6)),
        trainer(("Onix", 20)),
        trainer(("Onix", 5), gym=True),
        trainer(),
    )
    supply = trainer_exp_supply(
        (0, 1),
        5,
        checkpoints_for_map=lambda map_id: checkpoints,
        species_by_name=lambda name: SimpleNamespace(base_experience_yield=species[name]),
    )
    assert supply == (52 * 6 + 53 * 6) * 1.5 / 7


def test_trainer_exp_supply_is_zero_when_the_map_cannot_be_read():
    from modules.nuzlocke.training_maps import trainer_exp_supply

    def broken(map_id):
        raise KeyError(map_id)

    assert trainer_exp_supply((0, 1), 5, checkpoints_for_map=broken) == 0.0
