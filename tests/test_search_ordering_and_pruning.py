"""The search tries the highest expected damage first and drops moves the model sees as strictly weaker (owner, 2026-11-22).

Roxanne's Nosepass (Block, Harden, Tackle, Rock Tomb) against a Mudkip used to take 129k nodes and 80 s offline to finish, and never finished in
the live budget, so the bot could not tell it was ready. Mud-slap (an accuracy drop the model ignores) kept Water Gun from dominating it, and Harden
split every position into six copies by a stage that only physical moves read.
"""

from modules.battle_expectiminimax import (
    Expectiminimax,
    OpponentPolicy,
    SearchConfig,
    SearchMove,
    SearchResultCategory,
    SearchState,
    _by_expected_damage,
    _cross_stat_dominance_is_safe,
    _expected_damage,
    _prune_dominated_player_moves,
    _secondary_effect_is_modelled,
    _stage_is_read,
)


def move(name, low, high, accuracy=1.0, **fields):
    fields.setdefault("critical_damage_max", high * 2 if high else None)
    return SearchMove(
        index=fields.pop("index", 0), name=name, damage_min=low, damage_max=high, accuracy=accuracy, **fields
    )


WATER_GUN = move("Water Gun", 11, 14, damage_stat="special_attack", index=0)
MUD_SLAP = move("Mud-slap", 5, 6, secondary_chance=1.0, secondary_effect="ACCURACY_DOWN_HIT", index=1)
TACKLE = move("Tackle", 1, 2, 0.95, index=3)
BLOCK = move("Block", 0, 0, secondary_effect="MEAN_LOOK", index=0)
HARDEN = move("Harden", 0, 0, secondary_effect="DEFENSE_UP", index=1)
FOE_TACKLE = move("Tackle", 5, 6, 0.95, index=2)
ROCK_TOMB = move("Rock Tomb", 10, 12, 0.8, secondary_chance=1.0, secondary_effect="SPEED_DOWN_HIT", index=3)


def nosepass_state(player_hp=40):
    return SearchState(
        player_hp,
        40,
        34,
        34,
        (WATER_GUN, MUD_SLAP, TACKLE),
        (BLOCK, HARDEN, FOE_TACKLE, ROCK_TOMB),
        18,
        14,
        battle_objective="defeat",
        campaign_owned=True,
    )


class TestExpectedDamageOrder:
    def test_a_risky_heavy_hit_outranks_a_reliable_weak_one(self):
        heavy = move(
            "Hyper Beam", 100, 120, 0.7, index=0
        )  # 0.7 x 110 is about 77 (plus critical), against Tackle's about 1.4
        assert _expected_damage(heavy) > _expected_damage(TACKLE)
        ordered = _by_expected_damage((TACKLE, heavy))
        assert [m.name for m in ordered] == ["Hyper Beam", "Tackle"]

    def test_accuracy_discounts_damage_and_status_moves_come_last(self):
        sure, shaky = move("Sure", 20, 20, 1.0), move("Shaky", 28, 28, 0.6)
        assert _expected_damage(sure) > _expected_damage(shaky)
        assert [m.name for m in _by_expected_damage((HARDEN, shaky, sure))] == ["Sure", "Shaky", "Harden"]

    def test_ties_keep_their_given_order(self):
        a, b = move("A", 10, 10, index=0), move("B", 10, 10, index=1)
        assert [m.name for m in _by_expected_damage((a, b))] == ["A", "B"]
        assert [m.name for m in _by_expected_damage((b, a))] == ["B", "A"]


class TestModelledEffects:
    def test_only_effects_the_search_applies_count(self):
        assert not _secondary_effect_is_modelled(MUD_SLAP)  # an accuracy drop the tree never applies
        assert not _secondary_effect_is_modelled(move("Scratch", 3, 4, secondary_effect="HIT"))
        assert not _secondary_effect_is_modelled(move("Headbutt", 8, 9, secondary_effect="FLINCH_HIT"))
        assert _secondary_effect_is_modelled(move("Thunder Wave", 0, 0, secondary_effect="PARALYZE"))
        assert _secondary_effect_is_modelled(move("Ember", 5, 6, secondary_effect="BURN_HIT"))
        assert _secondary_effect_is_modelled(move("Absorb", 4, 5, secondary_effect="ABSORB"))
        assert _secondary_effect_is_modelled(HARDEN)


class TestUnreadStages:
    def test_harden_is_unread_by_a_special_attacker_but_read_by_a_physical_one(self):
        special_only = SearchState(40, 40, 34, 34, (WATER_GUN,), (BLOCK, HARDEN), 18, 14)
        assert not _stage_is_read(special_only, target_is_player=False, stat="defense")
        physical = SearchState(40, 40, 34, 34, (WATER_GUN, TACKLE), (BLOCK, HARDEN), 18, 14)
        assert _stage_is_read(physical, target_is_player=False, stat="defense")

    def test_speed_and_unknown_stats_are_always_read_and_so_is_everything_with_a_bench(self):
        state = nosepass_state()
        assert _stage_is_read(state, False, "speed")
        assert _stage_is_read(state, False, "evasion")
        from modules.battle_expectiminimax import SearchSwitch

        bench = SearchState(
            40,
            40,
            34,
            34,
            (WATER_GUN,),
            (BLOCK, HARDEN),
            18,
            14,
            player_switches=(SearchSwitch(party_index=1, name="Zigzagoon", hp=20, max_hp=20, moves=(TACKLE,)),),
        )
        assert _stage_is_read(bench, False, "defense")

    def test_an_attack_stat_is_read_only_by_its_owners_damaging_moves(self):
        state = SearchState(40, 40, 34, 34, (WATER_GUN,), (FOE_TACKLE,), 18, 14)
        assert _stage_is_read(state, True, "special_attack")
        assert not _stage_is_read(state, True, "attack")  # our Water Gun never reads our own Attack


class TestDominance:
    def test_water_gun_dominates_mud_slap_and_tackle_through_any_number_of_hardens(self):
        state = nosepass_state()
        assert _cross_stat_dominance_is_safe(state, WATER_GUN)
        kept = _prune_dominated_player_moves((WATER_GUN, MUD_SLAP, TACKLE), state)
        assert [m.name for m in kept] == ["Water Gun"]

    def test_without_a_state_nothing_crosses_a_damage_stat(self):
        kept = _prune_dominated_player_moves((WATER_GUN, MUD_SLAP, TACKLE))
        assert "Mud-slap" in [m.name for m in kept]

    def test_a_foe_that_can_raise_the_dominators_defense_blocks_it(self):
        amnesia = move("Amnesia", 0, 0, secondary_effect="SPECIAL_DEFENSE_UP", index=1)
        state = SearchState(40, 40, 34, 34, (WATER_GUN, MUD_SLAP), (BLOCK, amnesia), 18, 14)
        assert not _cross_stat_dominance_is_safe(state, WATER_GUN)
        assert "Mud-slap" in [m.name for m in _prune_dominated_player_moves((WATER_GUN, MUD_SLAP), state)]

    def test_an_existing_stage_on_those_stats_blocks_it(self):
        state = SearchState(
            40, 40, 34, 34, (WATER_GUN, MUD_SLAP), (BLOCK,), 18, 14, opponent_stat_stages=(("special_defense", 1),)
        )
        assert not _cross_stat_dominance_is_safe(state, WATER_GUN)

    def test_a_weaker_move_that_is_more_accurate_or_has_a_wider_critical_range_survives(self):
        reliable = move("Reliable", 10, 12, 1.0, index=0)
        stronger_but_shaky = move("Shaky", 11, 14, 0.7, index=1)
        assert len(_prune_dominated_player_moves((reliable, stronger_but_shaky))) == 2
        low_crit = move("LowCrit", 11, 14, 1.0, index=0, critical_damage_max=15)
        high_crit = move("HighCrit", 10, 12, 1.0, index=1, critical_damage_max=40)
        assert len(_prune_dominated_player_moves((low_crit, high_crit))) == 2


class TestNosepassLineFinishes:
    def test_the_matchup_that_took_129k_nodes_settles_in_a_few_hundred(self):
        config = SearchConfig(
            opponent_policy=OpponentPolicy.CONSERVATIVE, max_turns=5, max_nodes=16_000, max_duration_seconds=30
        )
        result = Expectiminimax(config).evaluate(nosepass_state())
        assert result.category is SearchResultCategory.TERMINAL_COMPLETE
        assert result.expanded_nodes < 2_000
        assert result.action_name == "Water Gun"
        # the answer is the one the unpruned 129k-node search gave (0.873 at the stats used live-like here)
        assert 0.80 < result.win_probability < 0.95
