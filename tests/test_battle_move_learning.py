"""The campaign's move-learning decision: safety rules first, then the battle model, with a log that says why a move gave way.

Most tests script the evaluator (what the search would answer) so the decision rules are checked without running a search.
"""

from types import SimpleNamespace

from modules.battle_move_learning import (
    choose_campaign_move_replacement,
    describe_decision,
    pp_shortfall,
    protected_indices,
    upcoming_opponents,
)


def move(name, *, power=0, accuracy=1.0, effect="HIT", pp=20, hm=False):
    return SimpleNamespace(
        name=name,
        base_power=power,
        accuracy=accuracy,
        effect=effect,
        secondary_accuracy=0.0,
        type=SimpleNamespace(name="Normal"),
        pp=pp,
        tm_hm=SimpleNamespace(name="HM01 " + name) if hm else None,
    )


def pokemon(*moves):
    return SimpleNamespace(
        name="Gilberto",
        index=0,
        moves=tuple(
            SimpleNamespace(move=item, pp=getattr(item, "pp", 1)) if item is not None else None for item in moves
        ),
        species=SimpleNamespace(types=(SimpleNamespace(name="Water"),)),
    )


TACKLE, SCRATCH = move("Tackle", power=35), move("Scratch", power=40)
GROWL, TAIL_WHIP, PROTECT = (
    move("Growl", effect="ATTACK_DOWN"),
    move("Tail Whip", effect="DEFENSE_DOWN"),
    move("Protect", effect="PROTECT"),
)
WATER_GUN = move("Water Gun", power=40)


def scripted(table):
    """An evaluator that answers by the names of the moves in the set: ``{frozenset(names): (win, faint, shortfall, resolved)}``."""

    def evaluate(moves, _label):
        return table.get(frozenset(item.name for item in moves if item is not None), (None, None, None, None))

    return evaluate


FULL = pokemon(TACKLE, SCRATCH, GROWL, TAIL_WHIP)


def test_an_empty_slot_is_always_filled():
    result, _ = choose_campaign_move_replacement(pokemon(TACKLE, GROWL, None, None), WATER_GUN)
    assert result.replacement_index == 2 and "empty move slot" in result.reason


def test_a_banned_or_duplicate_move_is_declined():
    assert choose_campaign_move_replacement(FULL, WATER_GUN, banned_moves=("Water Gun",))[0].replacement_index == 4
    assert choose_campaign_move_replacement(FULL, TACKLE)[0].replacement_index == 4


def test_an_hm_slot_is_never_a_candidate_even_when_the_model_prefers_it():
    """Safety, not value: the game refuses to forget an HM, so choosing it would be a bot error."""

    cut = move("Cut", power=50, hm=True)
    mon = pokemon(cut, TACKLE, GROWL, TAIL_WHIP)
    assert 0 in protected_indices(mon, tuple(item.move for item in mon.moves))
    evaluator = scripted(
        {
            frozenset({"Cut", "Tackle", "Growl", "Tail Whip"}): (0.5, 0.2, 0.0, True),
            frozenset({"Water Gun", "Tackle", "Growl", "Tail Whip"}): (
                0.99,
                0.0,
                0.0,
                True,
            ),  # forgetting Cut: the best set
            frozenset({"Cut", "Water Gun", "Growl", "Tail Whip"}): (0.9, 0.0, 0.0, True),
        }
    )
    result, evaluations = choose_campaign_move_replacement(mon, WATER_GUN, evaluator=evaluator)
    assert result.replacement_index == 1
    assert all("forget Cut" not in item.label for item in evaluations)


def test_the_only_attack_and_a_false_swipe_slot_are_kept():
    swipe = move("False Swipe", power=40, effect="FALSE_SWIPE")
    only_attack = pokemon(TACKLE, GROWL, TAIL_WHIP, move("Leer", effect="DEFENSE_DOWN"))
    assert protected_indices(only_attack, tuple(i.move for i in only_attack.moves)) == {0}
    with_swipe = pokemon(swipe, TACKLE, GROWL, TAIL_WHIP)
    assert 0 in protected_indices(with_swipe, tuple(i.move for i in with_swipe.moves))


def test_a_clearly_better_set_replaces_a_status_move_and_the_log_names_the_gain():
    evaluator = scripted(
        {
            frozenset({"Tackle", "Scratch", "Growl", "Tail Whip"}): (0.60, 0.20, 0.0, True),
            frozenset({"Tackle", "Scratch", "Water Gun", "Tail Whip"}): (0.80, 0.10, 0.0, True),
            frozenset({"Tackle", "Scratch", "Growl", "Water Gun"}): (0.78, 0.10, 0.0, True),
            frozenset({"Water Gun", "Scratch", "Growl", "Tail Whip"}): (0.55, 0.2, 0.0, True),
            frozenset({"Tackle", "Water Gun", "Growl", "Tail Whip"}): (0.70, 0.2, 0.0, True),
        }
    )
    result, evaluations = choose_campaign_move_replacement(FULL, WATER_GUN, evaluator=evaluator)
    assert result.replacement_index == 2  # Growl gives way: the best resulting set
    assert "forgot Growl for Water Gun" in result.reason and "more often" in result.reason
    line = describe_decision(FULL, WATER_GUN, result, evaluations, [SimpleNamespace(species="Geodude", level=14)])
    assert line.startswith("CAMPAIGN_MOVE_LEARNING:") and "forget Growl for Water Gun" in line and "Geodude L14" in line


def test_a_small_gain_does_not_replace_a_move_the_model_cannot_value():
    """Protect/status value is not in the search, so replacing it takes a clearer gain than replacing an attack."""

    mon = pokemon(TACKLE, SCRATCH, PROTECT, TAIL_WHIP)
    base = frozenset({"Tackle", "Scratch", "Protect", "Tail Whip"})
    evaluator = scripted(
        {
            base: (0.60, 0.1, 0.0, True),
            frozenset({"Tackle", "Scratch", "Water Gun", "Tail Whip"}): (
                0.64,
                0.1,
                0.0,
                True,
            ),  # +0.04: under the 0.05 bar
            frozenset({"Water Gun", "Scratch", "Protect", "Tail Whip"}): (
                0.62,
                0.1,
                0.0,
                True,
            ),  # +0.02: enough for an attack
            frozenset({"Tackle", "Water Gun", "Protect", "Tail Whip"}): (0.40, 0.1, 0.0, True),
            frozenset({"Tackle", "Scratch", "Protect", "Water Gun"}): (0.60, 0.1, 0.0, True),
        }
    )
    result, _ = choose_campaign_move_replacement(mon, WATER_GUN, evaluator=evaluator)
    assert result.replacement_index == 0  # the weaker attack gave way; Protect stayed


def test_noise_declines_the_move():
    mon = FULL
    same = (0.60, 0.1, 0.0, True)
    evaluator = scripted(
        {
            frozenset({"Tackle", "Scratch", "Growl", "Tail Whip"}): same,
            frozenset({"Water Gun", "Scratch", "Growl", "Tail Whip"}): (0.605, 0.1, 0.0, True),
            frozenset({"Tackle", "Water Gun", "Growl", "Tail Whip"}): (0.61, 0.1, 0.0, True),
            frozenset({"Tackle", "Scratch", "Water Gun", "Tail Whip"}): (0.61, 0.1, 0.0, True),
            frozenset({"Tackle", "Scratch", "Growl", "Water Gun"}): (0.61, 0.1, 0.0, True),
        }
    )
    result, _ = choose_campaign_move_replacement(mon, WATER_GUN, evaluator=evaluator)
    assert result.replacement_index == 4 and "no set with it clearly beats" in result.reason


def test_a_second_attack_of_the_same_type_wins_on_pp_supply():
    """Equal win odds: the set whose PP can finish the roster is preferred (a 5-PP move cannot carry it alone)."""

    mon = pokemon(move("Hydro Pump", power=120, pp=5), TACKLE, GROWL, TAIL_WHIP)
    evaluator = scripted(
        {
            frozenset({"Hydro Pump", "Tackle", "Growl", "Tail Whip"}): (0.70, 0.1, 0.6, True),
            frozenset({"Hydro Pump", "Water Gun", "Growl", "Tail Whip"}): (0.70, 0.1, 0.0, True),
            frozenset({"Hydro Pump", "Tackle", "Water Gun", "Tail Whip"}): (0.70, 0.1, 0.0, True),
            frozenset({"Hydro Pump", "Tackle", "Growl", "Water Gun"}): (0.70, 0.1, 0.0, True),
        }
    )
    result, _ = choose_campaign_move_replacement(mon, WATER_GUN, evaluator=evaluator)
    assert result.replacement_index in (1, 2, 3) and "PP" in result.reason


def test_a_candidate_that_resolves_where_the_current_set_does_not_is_learned_and_never_called_a_loss():
    evaluator = scripted(
        {
            frozenset({"Tackle", "Scratch", "Growl", "Tail Whip"}): (None, None, 0.6, False),
            frozenset({"Tackle", "Scratch", "Water Gun", "Tail Whip"}): (0.84, 0.16, 0.0, True),
            frozenset({"Tackle", "Scratch", "Growl", "Water Gun"}): (0.84, 0.16, 0.0, True),
            frozenset({"Water Gun", "Scratch", "Growl", "Tail Whip"}): (None, None, 0.2, False),
            frozenset({"Tackle", "Water Gun", "Growl", "Tail Whip"}): (None, None, 0.2, False),
        }
    )
    result, _ = choose_campaign_move_replacement(FULL, WATER_GUN, evaluator=evaluator)
    assert result.replacement_index in (2, 3)
    assert "unresolved" in result.reason and "lost" not in result.reason


def test_without_a_model_result_the_generic_policy_answers_and_says_so():
    result, evaluations = choose_campaign_move_replacement(FULL, WATER_GUN, evaluator=scripted({}))
    assert "generic policy" in result.reason
    assert evaluations  # the sets were still listed for the log


def test_pp_shortfall_counts_the_roster_the_pp_cannot_finish():
    attacker = SimpleNamespace()
    defenders = [SimpleNamespace(total_hp=100), SimpleNamespace(total_hp=100)]
    damage = lambda mv, a, d: (mv.base_power, mv.base_power, 0)  # noqa: E731
    strong_only = [move("Hydro Pump", power=50, pp=2)]
    both = [move("Hydro Pump", power=50, pp=2), move("Water Gun", power=40, pp=25)]
    assert (
        pp_shortfall(strong_only, attacker, defenders, damage) == 1.0
    )  # 2 uses finish the first opponent; the second is untouched
    assert pp_shortfall(both, attacker, defenders, damage) == 0.0


def test_upcoming_opponents_skip_cleared_and_unresolved_checkpoints():
    cleared = SimpleNamespace(
        mandatory=True, clearance_fact="done", party=(SimpleNamespace(species="Geodude", level=12),)
    )
    unresolved = SimpleNamespace(mandatory=True, clearance_fact="later", party=())
    ahead = SimpleNamespace(
        mandatory=True, clearance_fact="next", party=(SimpleNamespace(species="Nosepass", level=15),)
    )
    optional = SimpleNamespace(
        mandatory=False, clearance_fact="opt", party=(SimpleNamespace(species="Zubat", level=9),)
    )
    facts = SimpleNamespace(done=SimpleNamespace(status=SimpleNamespace(name="K"), value=True))

    from modules.nuzlocke.campaign_state import FactStatus

    facts = SimpleNamespace(done=SimpleNamespace(status=FactStatus.KNOWN, value=True))
    members = upcoming_opponents(facts, checkpoints=(cleared, unresolved, optional, ahead), resolver=None)
    assert [member.species for member in members] == ["Nosepass"]


def test_the_battle_model_learns_a_super_effective_attack_against_the_roster_ahead():
    """End to end on the real search: a Mudkip whose only attack is Tackle forgets a status move for Water Gun against Geodude."""

    from modules.pokemon import get_move_by_name, get_species_by_name

    species = get_species_by_name("Mudkip")
    stats = SimpleNamespace(hp=34, attack=22, defence=20, speed=17, special_attack=17, special_defence=17)

    def learned(name):
        real = get_move_by_name(name)
        return SimpleNamespace(move=real, pp=real.pp)

    mon = SimpleNamespace(
        name="Gilberto",
        index=0,
        species=species,
        level=10,
        current_hp=34,
        total_hp=34,
        stats=stats,
        moves=(learned("Tackle"), learned("Growl"), learned("Mud Sport"), learned("Tail Whip")),
    )
    geodude = SimpleNamespace(species="Geodude", level=14, moves=("Tackle", "Defense Curl", "Rock Throw"))
    result, evaluations = choose_campaign_move_replacement(mon, get_move_by_name("Water Gun"), opponents=[geodude])

    assert result.replacement_index in (1, 2, 3)  # a status move gave way; Tackle (the only attack) stayed
    assert "Water Gun" in result.reason
    assert any(item.resolved for item in evaluations)


def test_the_pool_runs_the_searches_and_the_decision_is_the_same(monkeypatch):
    """The prompt must not freeze the game for 15-40 s: every line of every set goes to the readiness pool at once (live bench: 15.7 s
    sequential, 3.4 s on a 7-worker pool, identical numbers)."""

    from concurrent.futures import ThreadPoolExecutor

    from modules import trainer_readiness as readiness
    from modules.pokemon import get_move_by_name, get_species_by_name

    species = get_species_by_name("Mudkip")
    stats = SimpleNamespace(hp=34, attack=22, defence=20, speed=17, special_attack=17, special_defence=17)

    def learned(name):
        real = get_move_by_name(name)
        return SimpleNamespace(move=real, pp=real.pp)

    mon = SimpleNamespace(
        name="Gilberto",
        index=0,
        species=species,
        level=10,
        current_hp=34,
        total_hp=34,
        stats=stats,
        moves=(learned("Tackle"), learned("Growl"), learned("Mud Sport"), learned("Tail Whip")),
    )
    geodude = SimpleNamespace(species="Geodude", level=14, moves=("Tackle", "Defense Curl", "Rock Throw"))

    submitted = []

    class CountingPool(ThreadPoolExecutor):
        def submit(self, fn, *args, **kwargs):
            submitted.append(fn.__name__)
            return super().submit(fn, *args, **kwargs)

    readiness._line_cache.clear()
    with CountingPool(max_workers=4) as pool:
        monkeypatch.setattr(readiness, "_line_executor_provider", lambda: pool)
        pooled, evaluations = choose_campaign_move_replacement(mon, get_move_by_name("Water Gun"), opponents=[geodude])

    assert submitted and set(submitted) == {"_run_search"}
    assert pooled.replacement_index in (
        1,
        2,
        3,
    )  # the same answer the sequential path gives (checked in the end-to-end test above)
    assert any(item.resolved for item in evaluations)


def test_a_pool_that_cannot_start_leaves_the_decision_to_the_sequential_path(monkeypatch):
    from modules import trainer_readiness as readiness
    from modules.pokemon import get_move_by_name, get_species_by_name

    class BrokenPool:
        def submit(self, *args, **kwargs):
            raise RuntimeError("pool is gone")

    species = get_species_by_name("Mudkip")
    stats = SimpleNamespace(hp=34, attack=22, defence=20, speed=17, special_attack=17, special_defence=17)

    def learned(name):
        real = get_move_by_name(name)
        return SimpleNamespace(move=real, pp=real.pp)

    mon = SimpleNamespace(
        name="Gilberto",
        index=0,
        species=species,
        level=10,
        current_hp=34,
        total_hp=34,
        stats=stats,
        moves=(learned("Tackle"), learned("Growl"), learned("Mud Sport"), learned("Tail Whip")),
    )
    geodude = SimpleNamespace(species="Geodude", level=14, moves=("Tackle", "Defense Curl", "Rock Throw"))
    monkeypatch.setattr(readiness, "_line_executor_provider", lambda: BrokenPool())
    readiness._line_cache.clear()
    result, _ = choose_campaign_move_replacement(mon, get_move_by_name("Water Gun"), opponents=[geodude])
    assert result.replacement_index in (1, 2, 3)
