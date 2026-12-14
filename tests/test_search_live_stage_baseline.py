"""The live damage ranges already include the stat stages in force; only the change from them may scale a range.

Live run 66 (Petalburg Woods grunt): a Poochyena at +4 Attack after Howls had live damage 21, the search projected 63 (x3 again) and
every line looked lethal, so the bot played timidly and the party wiped.
"""

from modules.battle_expectiminimax import SearchMove, SearchState, _relative_damage, _stat_effect_info

TACKLE = SearchMove(0, "Tackle", 17, 21, critical_damage_max=42)


def state(**changes):
    values = dict(
        player_hp=17,
        player_max_hp=17,
        opponent_hp=2,
        opponent_max_hp=25,
        player_moves=(),
        opponent_moves=(TACKLE,),
    )
    values.update(changes)
    return SearchState(
        *[
            values[name]
            for name in (
                "player_hp",
                "player_max_hp",
                "opponent_hp",
                "opponent_max_hp",
                "player_moves",
                "opponent_moves",
            )
        ],
        **{
            key: value
            for key, value in values.items()
            if key
            not in ("player_hp", "player_max_hp", "opponent_hp", "opponent_max_hp", "player_moves", "opponent_moves")
        }
    )


def test_damage_at_the_live_stage_is_not_scaled_again():
    boosted = (("attack", 4),)
    root = state(opponent_stat_stages=boosted, root_opponent_stat_stages=boosted)
    assert _relative_damage(root, TACKLE, 21, attacker_is_player=False) == 21
    assert _relative_damage(root, TACKLE, 42, attacker_is_player=False) == 42


def test_a_further_boost_scales_by_the_change_only():
    root = state(opponent_stat_stages=(("attack", 5),), root_opponent_stat_stages=(("attack", 4),))
    # +5 over +4 is 3.5 / 3.0
    assert _relative_damage(root, TACKLE, 21, attacker_is_player=False) == round(21 * 3.5 / 3.0)


def test_a_boost_that_wears_off_scales_back_down():
    root = state(opponent_stat_stages=(), root_opponent_stat_stages=(("attack", 2),))
    assert _relative_damage(root, TACKLE, 20, attacker_is_player=False) == 10


def test_the_defenders_own_live_stage_is_a_baseline_too():
    # our Defense is +1 live, the figure already reflects it; staying at +1 changes nothing
    root = state(player_stat_stages=(("defense", 1),), root_player_stat_stages=(("defense", 1),))
    assert _relative_damage(root, TACKLE, 20, attacker_is_player=False) == 20


def test_without_any_stage_nothing_changes():
    assert _relative_damage(state(), TACKLE, 20, attacker_is_player=False) == 20


def test_the_opponents_howl_is_a_modelled_attack_boost():
    howl = SearchMove(1, "Howl", secondary_effect="ATTACK_UP")
    assert _stat_effect_info(howl, attacker_is_player=False) == (False, "attack", 1)


def test_the_planner_path_projects_a_boosted_foes_live_damage_unchanged():
    from modules.battle_expectiminimax import SearchConfig, search_planner_context
    from modules.battle_planner import PlannerContext, PlannerMove, PlannerOpponentMove

    context = PlannerContext(
        "Poochyena",
        17,
        17,
        "Poochyena",
        2,
        moves=(PlannerMove(0, "Tackle", 2, 3),),
        opponent_moves=(PlannerOpponentMove("Tackle", 17, 21, accuracy=1.0, critical_damage_max=42),),
        opponent_response_facts_complete=True,
        opponent_stat_stages=(("attack", 4),),
        active_speed=10,
        opponent_speed=20,
    )
    result = search_planner_context(context, config=SearchConfig(max_turns=1, max_duration_seconds=None))
    assert result is not None and result.immediate_projection is not None
    hits = [outcome.damage for outcome in result.immediate_projection.opponent_responses if outcome.damage]
    assert hits and max(hits) <= 42, hits  # the live figures, critical included; run 66 showed 51/63/126
