import pytest
from types import SimpleNamespace

from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon
from modules.trainer_readiness import (
    TrainerReadinessMember,
    _damage_range,
    _neutral_stats,
    _preparation_line_is_sufficient,
    assess_trainer_checkpoint,
)
from modules.battle_expectiminimax import SearchResultCategory
from modules.battle_readiness import BattleReadiness, BattleReadinessStatus
from modules.modes.campaign import _known_trainer_checkpoint_on_route
from modules.pokemon import get_move_by_name, get_species_by_name


@pytest.fixture(autouse=True)
def _calvin_registered(monkeypatch):
    """These tests exercise the registry mechanisms with a hand-built Calvin; production derives him from geometry."""

    from tests.checkpoint_fixtures import register_calvin

    register_calvin(monkeypatch)


class FakeType:
    def __init__(self, name, *, effectiveness=None, physical=True):
        self.name = name
        self.is_physical = physical
        self._effectiveness = effectiveness or {}

    def get_effectiveness_against(self, other):
        return self._effectiveness.get(other.name, 1.0)


def _species(name, type_, *, hp=10, attack=5, defence=5, speed=5):
    return SimpleNamespace(
        name=name,
        types=[type_],
        abilities=[],
        base_stats=SimpleNamespace(
            hp=hp,
            attack=attack,
            defence=defence,
            speed=speed,
            special_attack=attack,
            special_defence=defence,
        ),
    )


def _move(name, type_, power=40):
    return SimpleNamespace(name=name, type=type_, base_power=power, accuracy=1.0, priority=0)


def test_trainer_readiness_keeps_immunities_as_zero_damage(monkeypatch):
    flying = FakeType("Flying")
    ground = FakeType("Ground", effectiveness={"Flying": 0.0})
    move = _move("Mud-Slap", ground)
    attacker = SimpleNamespace(
        level=10,
        stats=SimpleNamespace(attack=30, special_attack=30),
        types=[ground],
    )
    defender = SimpleNamespace(
        level=5,
        stats=SimpleNamespace(defence=20, special_defence=20),
        types=[flying],
    )

    assert _damage_range(move, attacker, defender) == (0, 0, 0)


def test_known_trainer_with_a_one_turn_line_is_ready(monkeypatch):
    normal = FakeType("Normal")
    player_species = _species("Starter", normal, hp=40, attack=100, defence=40, speed=100)
    trainer_species = _species("Poochyena", normal, hp=10, attack=5, defence=5, speed=5)
    tackle = _move("Tackle", normal)

    monkeypatch.setattr(
        "modules.trainer_readiness.get_species_by_name",
        lambda name: player_species if name == "Starter" else trainer_species,
    )
    monkeypatch.setattr("modules.trainer_readiness.get_move_by_name", lambda name: tackle)

    party_member = TrainerReadinessMember(
        0,
        "Starter",
        "Starter",
        10,
        40,
        40,
        100,
        (SimpleNamespace(move=tackle, pp=20),),
        SimpleNamespace(
            hp=40,
            attack=100,
            defence=40,
            speed=100,
            special_attack=100,
            special_defence=40,
        ),
    )
    checkpoint = TrainerCheckpoint(
        "test:trainer",
        (0, 17),
        "trainer:test",
        "Test trainer",
        (TrainerPokemon("Poochyena", 5, ("Tackle",)),),
    )

    readiness = assess_trainer_checkpoint(checkpoint, (party_member,))

    assert readiness.status is BattleReadinessStatus.READY
    assert readiness.ready is True
    assert readiness.search is not None
    assert readiness.lead_party_index == 0
    assert readiness.lead_source == "party"


def test_known_trainer_with_low_hp_is_prepare_even_when_the_line_wins(monkeypatch):
    normal = FakeType("Normal")
    player_species = _species("Starter", normal, hp=40, attack=100, defence=40, speed=100)
    trainer_species = _species("Poochyena", normal, hp=10, attack=5, defence=5, speed=5)
    tackle = _move("Tackle", normal)

    monkeypatch.setattr(
        "modules.trainer_readiness.get_species_by_name",
        lambda name: player_species if name == "Starter" else trainer_species,
    )
    monkeypatch.setattr("modules.trainer_readiness.get_move_by_name", lambda name: tackle)

    party_member = TrainerReadinessMember(
        0,
        "Starter",
        "Starter",
        10,
        9,
        40,
        100,
        (SimpleNamespace(move=tackle, pp=20),),
        SimpleNamespace(
            hp=40,
            attack=100,
            defence=40,
            speed=100,
            special_attack=100,
            special_defence=40,
        ),
    )
    checkpoint = TrainerCheckpoint(
        "test:trainer:low-hp",
        (0, 17),
        "trainer:test:low-hp",
        "Test trainer",
        (TrainerPokemon("Poochyena", 5, ("Tackle",)),),
    )

    readiness = assess_trainer_checkpoint(checkpoint, (party_member,))

    assert readiness.status is BattleReadinessStatus.PREPARE
    assert readiness.required_hp_ratio == 0.5


def test_intro_starter_projection_does_not_claim_readiness_for_a_non_progress_horizon_line():
    species = get_species_by_name("Treecko")
    stats = _neutral_stats(species, 5)
    member = TrainerReadinessMember(
        0,
        "Aron",
        "Treecko",
        5,
        stats.hp,
        stats.hp,
        stats.speed,
        tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in ("Pound", "Growl")),
        stats,
    )
    checkpoint = TrainerCheckpoint(
        "rom:BPEE0:532",
        (0, 18),
        "trainer:(0, 18):2",
        "May",
        (TrainerPokemon("Torchic", 5, ("Scratch", "Growl")),),
    )

    readiness = assess_trainer_checkpoint(checkpoint, (member,))

    assert readiness.status is BattleReadinessStatus.PREPARE
    assert readiness.search is not None
    assert readiness.search.complete is True
    # A weak line must never read as ready. The unresolved short search is now searched
    # deeper once, so the verdict rests on established numbers (a Pound-only Treecko wins
    # roughly one fight in five) instead of an unresolved horizon.
    assert readiness.win_probability is not None and readiness.win_probability < 0.5
    assert readiness.run_loss_probability is not None and readiness.run_loss_probability > 0.5


def test_horizon_projection_never_claims_mandatory_trainer_readiness():
    projection = SimpleNamespace(
        is_safe=True,
        category=SearchResultCategory.HORIZON_PROJECTION,
    )

    assert _preparation_line_is_sufficient(projection) is False


def test_preparation_accepts_a_strong_nonterminal_line_before_terminal_proof():
    species = get_species_by_name("Mudkip")
    checkpoint = TrainerCheckpoint(
        "rom:BPEE0:520",
        (0, 18),
        "trainer:(0, 18):2",
        "Brendan",
        (TrainerPokemon("Treecko", 5, ("Pound", "Leer")),),
    )

    def member_at(level):
        stats = _neutral_stats(species, level)
        return TrainerReadinessMember(
            0,
            "Leslie",
            "Mudkip",
            level,
            stats.hp,
            stats.hp,
            stats.speed,
            tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in ("Tackle", "Growl")),
            stats,
        )

    underprepared = assess_trainer_checkpoint(checkpoint, (member_at(5),))
    prepared = assess_trainer_checkpoint(checkpoint, (member_at(6),))

    assert underprepared.status is BattleReadinessStatus.PREPARE
    # Readiness uses the campaign-owned action set, which removes Growl when a
    # damaging move exists. The remaining line is not yet safe enough for the
    # live campaign planner, so preparation must continue.
    assert prepared.status is BattleReadinessStatus.PREPARE
    assert prepared.search is not None
    assert [root.action_name for root in prepared.search.root_evaluations] == ["Tackle"]
    assert prepared.search.run_loss_probability > 0.05


def test_trainer_readiness_can_select_a_safe_pc_lead_after_party_candidates_fail(monkeypatch):
    normal = FakeType("Normal")
    weak_species = _species("Weak", normal, hp=10, attack=5, defence=5, speed=5)
    strong_species = _species("Strong", normal, hp=40, attack=100, defence=40, speed=100)
    trainer_species = _species("Poochyena", normal, hp=10, attack=5, defence=5, speed=5)
    tackle = _move("Tackle", normal)

    monkeypatch.setattr(
        "modules.trainer_readiness.get_species_by_name",
        lambda name: {"Weak": weak_species, "Strong": strong_species, "Poochyena": trainer_species}[name],
    )
    monkeypatch.setattr("modules.trainer_readiness.get_move_by_name", lambda name: tackle)

    weak = TrainerReadinessMember(
        0,
        "Weak",
        "Weak",
        5,
        5,
        10,
        5,
        (SimpleNamespace(move=tackle, pp=20),),
        SimpleNamespace(hp=10, attack=5, defence=5, speed=5, special_attack=5, special_defence=5),
    )
    pc = TrainerReadinessMember(
        -1,
        "Strong",
        "Strong",
        10,
        40,
        40,
        100,
        (SimpleNamespace(move=tackle, pp=20),),
        SimpleNamespace(hp=40, attack=100, defence=40, speed=100, special_attack=100, special_defence=40),
    )
    checkpoint = TrainerCheckpoint(
        "test:trainer",
        (0, 17),
        "trainer:test",
        "Test trainer",
        (TrainerPokemon("Poochyena", 5, ("Tackle",)),),
    )

    readiness = assess_trainer_checkpoint(checkpoint, (weak,), pc_candidates=(pc,))

    assert readiness.status is BattleReadinessStatus.PREPARE
    assert readiness.lead_party_index == -1
    assert readiness.lead_source == "pc"
    assert readiness.roster_action == "withdraw_pc_candidate"


def test_forced_route_exposure_resolves_only_the_trainer_on_the_selected_path():
    trainer_id = "trainer:(0, 17):2"
    route_location = ((0, 17), (8, 8))
    overworld = SimpleNamespace(
        map_id=(0, 17),
        objects=(SimpleNamespace(trainer_id=trainer_id, trainer_defeated=False),),
        triggers=(
            SimpleNamespace(
                affordance_id=trainer_id,
                hazard_locations=frozenset({route_location}),
                activation_locations=frozenset(),
                engagement_locations=frozenset(),
                locations=frozenset({((0, 17), (8, 9))}),
            ),
        ),
    )
    route = SimpleNamespace(
        forced_trainer_exposure=True,
        actions=(SimpleNamespace(source=route_location, destination=route_location),),
    )
    analysis = SimpleNamespace(normal_route=route)
    goal = SimpleNamespace(constraints=SimpleNamespace(trainer_mode=SimpleNamespace(name="AVOID")))

    assert _known_trainer_checkpoint_on_route(overworld, goal, analysis) == trainer_id


def _engine_line(lead_hp, damage, accuracy, opponent_hp, opponent_damage, opponent_accuracy):
    """A real bounded readiness line, built exactly like the pre-battle adapter's."""

    from modules.battle_expectiminimax import (
        Expectiminimax,
        OpponentPolicy,
        SearchConfig,
        SearchMove,
        SearchState,
    )
    from modules.trainer_readiness import _PRE_BATTLE_SEARCH_NODES, _PRE_BATTLE_SEARCH_TURNS

    player = (SearchMove(0, "Scratch", damage[0], damage[1], accuracy),)
    opponent = (
        SearchMove(
            0,
            "Tackle",
            opponent_damage[0],
            opponent_damage[1],
            opponent_accuracy,
            critical_damage_max=opponent_damage[1] * 2,
        ),
    )
    return Expectiminimax(
        SearchConfig(
            opponent_policy=OpponentPolicy.CONSERVATIVE,
            max_turns=_PRE_BATTLE_SEARCH_TURNS,
            max_nodes=_PRE_BATTLE_SEARCH_NODES,
            max_duration_seconds=None,
        )
    ).evaluate(
        SearchState(
            lead_hp,
            lead_hp,
            opponent_hp,
            opponent_hp,
            player,
            opponent,
            20,
            18,
            battle_objective="defeat",
            campaign_owned=True,
        )
    )


def test_a_strong_lead_with_a_sub_100_accuracy_move_is_ready_despite_the_horizon_label():
    # A move that can miss can never close every branch, so the engine labels
    # even a lead that wins 99.6% of the time a horizon projection.  Readiness
    # must decide on the measured numbers instead.
    line = _engine_line(32, (8, 10), 0.95, 28, (4, 6), 0.95)

    assert line.win_probability > 0.95
    assert _preparation_line_is_sufficient(line) is True


def test_a_lv9_lead_is_ready_and_a_lv8_lead_is_not_against_the_same_trainer():
    ready = _engine_line(29, (7, 9), 0.95, 28, (4, 6), 0.95)
    not_ready = _engine_line(26, (5, 7), 0.95, 28, (4, 6), 0.95)

    assert _preparation_line_is_sufficient(ready) is True
    assert _preparation_line_is_sufficient(not_ready) is False  # about 70% win, 30% faint


def test_a_line_whose_battle_has_not_resolved_by_the_horizon_is_not_ready():
    # Needs more than five turns to finish: almost nothing has resolved.
    unresolved = _engine_line(26, (5, 7), 1.0, 28, (4, 6), 0.95)

    assert _preparation_line_is_sufficient(unresolved) is False


def test_horizon_acceptance_requires_small_unresolved_mass_and_unexhausted_budget():
    def line(**changes):
        values = dict(
            is_safe=False,
            category=SearchResultCategory.HORIZON_PROJECTION,
            complete=True,
            budget_exhaustion=None,
            win_probability=0.97,
            loss_probability=0.02,
            catastrophic_probability=0.02,
            minimum_safe_win_probability=0.90,
            maximum_safe_loss_probability=0.05,
            maximum_safe_catastrophic_probability=0.05,
        )
        values.update(changes)
        return SimpleNamespace(**values)

    assert _preparation_line_is_sufficient(line()) is True  # 1% unresolved
    assert _preparation_line_is_sufficient(line(win_probability=0.90, loss_probability=0.02)) is False  # 8%
    assert _preparation_line_is_sufficient(line(budget_exhaustion="nodes")) is False
    assert _preparation_line_is_sufficient(line(complete=False)) is False
    assert _preparation_line_is_sufficient(line(win_probability=0.88, loss_probability=0.11)) is False
    assert _preparation_line_is_sufficient(line(loss_probability=0.06, win_probability=0.94)) is False
    assert _preparation_line_is_sufficient(line(catastrophic_probability=0.06)) is False


def test_other_search_categories_are_never_sufficient():
    for category in (SearchResultCategory.INCOMPLETE,):
        result = SimpleNamespace(is_safe=True, category=category, win_probability=1.0, loss_probability=0.0)
        assert _preparation_line_is_sufficient(result) is False


def test_zero_time_budget_yields_unknown_never_ready():
    tackle = get_move_by_name("Tackle")
    member = TrainerReadinessMember(
        0,
        "Torchic",
        "Torchic",
        10,
        40,
        40,
        100,
        (SimpleNamespace(move=tackle, pp=20),),
        SimpleNamespace(hp=40, attack=100, defence=40, speed=100, special_attack=100, special_defence=40),
    )
    checkpoint = TrainerCheckpoint(
        "test:trainer",
        (0, 17),
        "trainer:test",
        "Test trainer",
        (TrainerPokemon("Poochyena", 5, ("Tackle",)),),
    )

    readiness = assess_trainer_checkpoint(checkpoint, (member,), time_budget_seconds=0.0)

    assert readiness.status is BattleReadinessStatus.UNKNOWN
    assert "time budget" in readiness.reason


class FakeLive:
    def __init__(self, level=5, hp=20, total=20, move="Tackle"):
        self.name = "Mon"
        self.species = SimpleNamespace(name="Treecko")
        self.level = level
        self.current_hp = hp
        self.total_hp = total
        self.is_egg = False
        self.stats = SimpleNamespace(hp=total, attack=10, defence=10, speed=12, special_attack=10, special_defence=10)
        self.moves = (SimpleNamespace(move=SimpleNamespace(name=move), pp=10),)


def _counting_assessment(monkeypatch):
    from modules import trainer_readiness as tr

    tr.clear_live_assessment_cache()
    calls = []
    monkeypatch.setattr(
        tr,
        "assess_trainer_checkpoint",
        lambda checkpoint, members, **kwargs: calls.append(1) or SimpleNamespace(status="ready", reason="ok"),
    )
    return tr, calls


def _checkpoint():
    return TrainerCheckpoint(
        "test:cache", (0, 17), "trainer:cache", "Cache", (TrainerPokemon("Poochyena", 5, ("Tackle",)),)
    )


def test_live_assessment_is_cached_for_the_same_trainer_and_party(monkeypatch):
    tr, calls = _counting_assessment(monkeypatch)
    party = [FakeLive()]
    first = tr.assess_live_trainer_checkpoint(_checkpoint(), party)
    second = tr.assess_live_trainer_checkpoint(_checkpoint(), party)
    assert first is second and len(calls) == 1


def test_any_hp_change_invalidates_the_cached_assessment(monkeypatch):
    # Win and faint probabilities depend on exact HP. A band key returned a stale "prepare" after a
    # heal (live run 19), so the key includes current HP.
    tr, calls = _counting_assessment(monkeypatch)
    tr.assess_live_trainer_checkpoint(_checkpoint(), [FakeLive(hp=20)])
    tr.assess_live_trainer_checkpoint(_checkpoint(), [FakeLive(hp=14)])  # hurt but above half
    assert len(calls) == 2
    tr.assess_live_trainer_checkpoint(_checkpoint(), [FakeLive(hp=14)])  # same state again
    assert len(calls) == 2


def test_growth_or_a_new_move_invalidates_the_cached_assessment(monkeypatch):
    tr, calls = _counting_assessment(monkeypatch)
    tr.assess_live_trainer_checkpoint(_checkpoint(), [FakeLive(level=5)])
    tr.assess_live_trainer_checkpoint(_checkpoint(), [FakeLive(level=6)])
    tr.assess_live_trainer_checkpoint(_checkpoint(), [FakeLive(level=6, move="Scratch")])
    tr.assess_live_trainer_checkpoint(_checkpoint(), [FakeLive(level=6, move="Scratch"), FakeLive()])
    assert len(calls) == 4


def test_a_time_budget_result_is_not_cached(monkeypatch):
    from modules import trainer_readiness as tr

    tr.clear_live_assessment_cache()
    calls = []
    monkeypatch.setattr(
        tr,
        "assess_trainer_checkpoint",
        lambda checkpoint, members, **kwargs: calls.append(1)
        or SimpleNamespace(status="unknown", reason="readiness assessment exceeded its 20.0s time budget"),
    )
    party = [FakeLive()]
    tr.assess_live_trainer_checkpoint(_checkpoint(), party)
    tr.assess_live_trainer_checkpoint(_checkpoint(), party)
    assert len(calls) == 2


def test_a_line_the_short_horizon_cannot_finish_is_searched_deeper_and_can_be_ready(monkeypatch):
    """Live runs 19 and 20: a Lv7 Mudkip vs Calvin's Lv5 Poochyena was an unresolved horizon at
    five turns ("prepare", so the bot trained for a fight it wins 99.8% of the time). The deeper
    second search resolves it.

    The deeper search is also bounded by wall-clock time (6 s). A slow or loaded machine (CI) ran out of time before the node budget and the
    line stayed unresolved, so the test gives it all the time it wants and lets the deterministic node budget decide."""

    from modules import trainer_readiness as tr

    monkeypatch.setattr(tr, "_PRE_BATTLE_DEEP_SECONDS", 600.0)

    species = get_species_by_name("Mudkip")
    stats = _neutral_stats(species, 7)
    member = TrainerReadinessMember(
        0,
        "Nancy",
        "Mudkip",
        7,
        stats.hp,
        stats.hp,
        stats.speed,
        tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in ("Tackle", "Growl", "Mud-slap")),
        stats,
    )
    checkpoint = TrainerCheckpoint(
        "route102:first_poochyena",
        (0, 17),
        "trainer:(0, 17):2",
        "Calvin",
        (TrainerPokemon("Poochyena", 5, ("Tackle", "Howl")),),
    )

    readiness = assess_trainer_checkpoint(checkpoint, (member,))

    assert readiness.status is BattleReadinessStatus.READY
    assert readiness.win_probability is not None and readiness.win_probability > 0.95


def test_the_deeper_search_runs_only_for_unresolved_lines(monkeypatch):
    from modules import trainer_readiness as tr

    calls = []

    class FakeSearch:
        def __init__(self, config):
            calls.append(config.max_turns)

        def evaluate(self, state):
            return SimpleNamespace(category=SearchResultCategory.TERMINAL_COMPLETE, is_safe=True)

    monkeypatch.setattr(tr, "Expectiminimax", FakeSearch)
    tr._search_pre_battle_line(object(), None)
    assert calls == [tr._PRE_BATTLE_SEARCH_TURNS]  # resolved at the short horizon: no second search


def test_deepening_is_limited_per_assessment(monkeypatch):
    from modules import trainer_readiness as tr

    calls = []

    class FakeSearch:
        def __init__(self, config):
            self.turns = config.max_turns

        def evaluate(self, state):
            calls.append(self.turns)
            return SimpleNamespace(category=SearchResultCategory.HORIZON_PROJECTION, is_safe=True, complete=True)

    monkeypatch.setattr(tr, "Expectiminimax", FakeSearch)
    budget = [2]
    for _ in range(4):
        tr._search_pre_battle_line(object(), None, budget)
    deep = [turns for turns in calls if turns == tr._PRE_BATTLE_DEEP_TURNS]
    assert len(deep) == 2 and len(calls) == 4 + 2


def test_a_background_assessment_returns_pending_then_the_settled_result_and_caches_it(monkeypatch):
    import time as _time
    from types import SimpleNamespace

    from modules import trainer_readiness as tr
    from modules.battle_readiness import BattleReadiness, BattleReadinessStatus

    checkpoint = TrainerCheckpoint(
        "bg:test", (0, 17), "trainer:bg", "BG", (TrainerPokemon("Poochyena", 5, ("Tackle",)),)
    )
    pokemon = SimpleNamespace(
        is_egg=False,
        current_hp=20,
        total_hp=20,
        level=9,
        name="Starter",
        species=SimpleNamespace(name="Treecko"),
        stats=SimpleNamespace(speed=30),
        moves=(),
    )
    calls = []

    def slow_assess(*args, **kwargs):
        calls.append(kwargs.get("time_budget_seconds"))
        _time.sleep(0.2)
        return BattleReadiness("bg:test", BattleReadinessStatus.READY, reason="settled")

    monkeypatch.setattr(tr, "assess_trainer_checkpoint", slow_assess)
    monkeypatch.setattr(tr, "BACKGROUND_ASSESSMENT", True)
    tr._live_assessment_cache.clear()
    tr._assessment_futures.clear()
    tr._assessment_latest.clear()

    first = tr.assess_live_trainer_checkpoint(checkpoint, [pokemon])
    assert first.status is BattleReadinessStatus.UNKNOWN and first.reason == tr.PENDING_REASON
    # Asking again while it runs does not start a second search.
    assert tr.assess_live_trainer_checkpoint(checkpoint, [pokemon]).reason == tr.PENDING_REASON
    deadline = _time.monotonic() + 3
    result = first
    while result.reason == tr.PENDING_REASON and _time.monotonic() < deadline:
        _time.sleep(0.05)
        result = tr.assess_live_trainer_checkpoint(checkpoint, [pokemon])
    assert result.status is BattleReadinessStatus.READY and result.reason == "settled"
    assert calls == [tr.BACKGROUND_ASSESSMENT_SECONDS]
    # Settled results are cached like synchronous ones.
    assert tr.assess_live_trainer_checkpoint(checkpoint, [pokemon]).reason == "settled"
    assert len(calls) == 1


def test_the_synchronous_path_is_unchanged_when_background_assessment_is_off(monkeypatch):
    from types import SimpleNamespace

    from modules import trainer_readiness as tr
    from modules.battle_readiness import BattleReadiness, BattleReadinessStatus

    checkpoint = TrainerCheckpoint(
        "sync:test", (0, 17), "trainer:sync", "S", (TrainerPokemon("Poochyena", 5, ("Tackle",)),)
    )
    pokemon = SimpleNamespace(
        is_egg=False,
        current_hp=20,
        total_hp=20,
        level=9,
        name="Starter",
        species=SimpleNamespace(name="Treecko"),
        stats=SimpleNamespace(speed=30),
        moves=(),
    )
    monkeypatch.setattr(tr, "BACKGROUND_ASSESSMENT", False)
    monkeypatch.setattr(
        tr,
        "assess_trainer_checkpoint",
        lambda *a, **k: BattleReadiness("sync:test", BattleReadinessStatus.READY, reason="now"),
    )
    tr._live_assessment_cache.clear()
    assert tr.assess_live_trainer_checkpoint(checkpoint, [pokemon]).reason == "now"


def test_a_queued_assessment_for_an_older_party_state_is_skipped():
    from modules import trainer_readiness as tr
    from modules.battle_readiness import BattleReadinessStatus

    checkpoint = TrainerCheckpoint("stale:test", (0, 17), "trainer:stale", "S", ())
    tr._assessment_latest["stale:test"] = "newer-key"
    result = tr._assessment_worker("older-key", checkpoint, (), None, 0.5)
    assert result.status is BattleReadinessStatus.UNKNOWN and result.reason == tr.SUPERSEDED_REASON


def test_a_deep_search_gets_a_bounded_slice_of_time(monkeypatch):
    from modules import trainer_readiness as tr
    from modules.battle_expectiminimax import SearchResultCategory

    seen = []

    class FakeResult:
        category = SearchResultCategory.HORIZON_PROJECTION

    class FakeSearch:
        def __init__(self, config):
            seen.append((config.max_turns, config.max_duration_seconds))

        def evaluate(self, state):
            return FakeResult()

    monkeypatch.setattr(tr, "Expectiminimax", FakeSearch)
    monkeypatch.setattr(tr, "_horizon_line_is_sufficient", lambda result: False)
    tr._search_pre_battle_line(object(), None, None)
    assert seen[0][0] == tr._PRE_BATTLE_SEARCH_TURNS
    assert seen[1] == (tr._PRE_BATTLE_DEEP_TURNS, tr._PRE_BATTLE_DEEP_SECONDS)
    seen.clear()
    tr._search_pre_battle_line(object(), 100.0, None)
    assert seen[1][1] <= tr._PRE_BATTLE_DEEP_SECONDS


def test_pc_candidates_use_the_cache_and_the_background_worker_instead_of_a_synchronous_search_every_call(monkeypatch):
    """Run 21: any boxed Pokémon switched caching and the worker off, so every refresh re-ran the full search on the emulator thread."""

    import time as _time
    from types import SimpleNamespace

    from modules import trainer_readiness as tr
    from modules.battle_readiness import BattleReadiness, BattleReadinessStatus

    checkpoint = TrainerCheckpoint(
        "pc:test", (0, 17), "trainer:pc", "PC", (TrainerPokemon("Poochyena", 5, ("Tackle",)),)
    )
    pokemon = SimpleNamespace(
        is_egg=False,
        current_hp=20,
        total_hp=20,
        level=9,
        name="Starter",
        species=SimpleNamespace(name="Treecko"),
        stats=SimpleNamespace(speed=30),
        moves=(),
    )

    def boxed(index, hp=20):
        return SimpleNamespace(party_index=index, species="Zigzagoon", level=4, max_hp=20, current_hp=hp, moves=())

    seen = []

    def slow_assess(*args, **kwargs):
        seen.append((kwargs.get("pc_candidates"), kwargs.get("time_budget_seconds")))
        _time.sleep(0.1)
        return BattleReadiness("pc:test", BattleReadinessStatus.READY, reason="settled")

    monkeypatch.setattr(tr, "assess_trainer_checkpoint", slow_assess)
    monkeypatch.setattr(tr, "BACKGROUND_ASSESSMENT", True)
    tr._live_assessment_cache.clear()
    tr._assessment_futures.clear()
    tr._assessment_latest.clear()

    pc = (boxed(-1),)
    first = tr.assess_live_trainer_checkpoint(checkpoint, [pokemon], pc_candidates=pc)
    assert first.reason == tr.PENDING_REASON  # returned at once; the search is on the worker thread
    deadline = _time.monotonic() + 3
    result = first
    while result.reason == tr.PENDING_REASON and _time.monotonic() < deadline:
        _time.sleep(0.05)
        result = tr.assess_live_trainer_checkpoint(checkpoint, [pokemon], pc_candidates=pc)
    assert result.reason == "settled"
    assert seen == [(pc, tr.BACKGROUND_ASSESSMENT_SECONDS)]  # the worker searched WITH the PC candidates
    assert tr.assess_live_trainer_checkpoint(checkpoint, [pokemon], pc_candidates=pc).reason == "settled"
    assert len(seen) == 1  # cached: asking again does not search again
    # A different boxed roster is a different question.
    assert (
        tr.assess_live_trainer_checkpoint(checkpoint, [pokemon], pc_candidates=(boxed(-1, hp=7),)).reason
        == tr.PENDING_REASON
    )


def test_a_roster_plan_that_needs_boxed_members_asks_for_a_roster_change(monkeypatch):
    """The party alone is not ready, but party plus the PC covers every opposing slot: withdraw the boxed member the plan leans on (owner, 2026-12-03)."""

    from modules import trainer_readiness as tr

    def member(index, name):
        return TrainerReadinessMember(
            index,
            name,
            name,
            10,
            30,
            30,
            10,
            (),
            SimpleNamespace(hp=30, attack=10, defence=10, speed=10, special_attack=10, special_defence=10),
        )

    party = (member(0, "Torchic"), member(1, "Taillow"))
    boxed = (member(-1, "Lotad"), member(-2, "Seedot"))
    calls = []

    def fake_party_assessment(checkpoint, members, **kwargs):
        calls.append(tuple(m.party_index for m in members))
        if len(members) == len(party):
            return BattleReadiness("rom:boss", BattleReadinessStatus.PREPARE, reason="no ready line")
        return BattleReadiness(
            "rom:boss",
            BattleReadinessStatus.READY,
            roster_plan=((0, -1), (1, -1)),
            roster_covered_opponents=2,
            roster_opponent_count=2,
            reason="plan",
        )

    monkeypatch.setattr(tr, "_assess_trainer_checkpoint_party", fake_party_assessment)
    result = tr.assess_trainer_checkpoint(SimpleNamespace(checkpoint_id="rom:boss"), party, pc_candidates=boxed)

    assert result.status is BattleReadinessStatus.PREPARE
    assert result.roster_action == "withdraw_pc_candidate" and result.lead_source == "pc"
    assert result.lead_party_index == -1 and result.lead_name == "Lotad"
    assert calls == [(0, 1), (0, 1, -1, -2)]


def test_a_ready_party_or_an_empty_pc_never_asks_for_a_roster_change(monkeypatch):
    from modules import trainer_readiness as tr

    ready = BattleReadiness("rom:boss", BattleReadinessStatus.READY, reason="ok")
    prepare = BattleReadiness("rom:boss", BattleReadinessStatus.PREPARE, reason="no ready line")
    member = TrainerReadinessMember(
        0,
        "A",
        "A",
        10,
        30,
        30,
        10,
        (),
        SimpleNamespace(hp=30, attack=10, defence=10, speed=10, special_attack=10, special_defence=10),
    )
    boxed = TrainerReadinessMember(-1, "B", "B", 10, 30, 30, 10, (), member.stats)
    monkeypatch.setattr(tr, "_assess_trainer_checkpoint_party", lambda *a, **k: ready)
    assert tr.assess_trainer_checkpoint(SimpleNamespace(), (member,), pc_candidates=(boxed,)) is ready
    monkeypatch.setattr(tr, "_assess_trainer_checkpoint_party", lambda *a, **k: prepare)
    assert tr.assess_trainer_checkpoint(SimpleNamespace(), (member,)) is prepare
    # the whole roster is no better: the party answer stands
    assert tr.assess_trainer_checkpoint(SimpleNamespace(), (member,), pc_candidates=(boxed,)) is prepare


def test_the_damage_race_estimate_tracks_finished_matchups_and_is_even_at_the_ratio():
    from types import SimpleNamespace

    from modules.battle_expectiminimax import SearchMove
    from modules.trainer_readiness import damage_race_estimate

    def state(player_hp, opponent_hp, mine, theirs):
        move = lambda dmg: (SearchMove(index=0, name="x", damage_min=dmg, damage_max=dmg, accuracy=1.0),)
        return SimpleNamespace(
            player_hp=player_hp, opponent_hp=opponent_hp, player_moves=move(mine), opponent_moves=move(theirs)
        )

    assert damage_race_estimate(state(40, 20, 10, 5)) > 0.95  # we need 2 turns, they need 8
    assert damage_race_estimate(state(10, 40, 5, 10)) < 0.01  # we need 8 turns, they need 1
    assert 0.4 < damage_race_estimate(state(20, 20, 10, 10)) < 0.8  # an even race
    assert damage_race_estimate(state(20, 20, 0, 10)) == 0.0 and damage_race_estimate(state(20, 20, 10, 0)) == 1.0
