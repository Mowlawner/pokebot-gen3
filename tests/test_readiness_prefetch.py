"""The next mandatory trainer's assessment is requested ahead of the gate (supervised run 8: the bot stood still waiting for it)."""

from types import SimpleNamespace

from modules.nuzlocke.campaign_state import FactStatus
from modules.nuzlocke.readiness_prefetch import ReadinessPrefetcher, next_uncleared_mandatory_checkpoint


def checkpoint(name, *, mandatory=True, fact=None, party=("x",)):
    return SimpleNamespace(checkpoint_id=name, mandatory=mandatory, clearance_fact=fact, party=party)


def facts(**cleared):
    return SimpleNamespace(
        **{name: SimpleNamespace(status=FactStatus.KNOWN, value=value) for name, value in cleared.items()}
    )


def test_the_first_uncleared_mandatory_checkpoint_in_campaign_order_is_chosen():
    order = [
        checkpoint("rival", fact="rival_done"),
        checkpoint("hazard", mandatory=False),
        checkpoint("grunt", fact="grunt_done"),
        checkpoint("roxanne", fact="roxanne_done"),
    ]
    assert next_uncleared_mandatory_checkpoint(facts(rival_done=True), order).checkpoint_id == "grunt"
    assert (
        next_uncleared_mandatory_checkpoint(facts(rival_done=True, grunt_done=True), order).checkpoint_id == "roxanne"
    )
    assert (
        next_uncleared_mandatory_checkpoint(facts(rival_done=True, grunt_done=True, roxanne_done=True), order) is None
    )


def test_an_unresolved_roster_stops_the_search_instead_of_skipping_ahead():
    order = [checkpoint("grunt", fact="g", party=()), checkpoint("roxanne", fact="r")]
    assert next_uncleared_mandatory_checkpoint(facts(), order) is None
    resolved = checkpoint("grunt", fact="g")
    assert next_uncleared_mandatory_checkpoint(facts(), order, resolver=lambda cp: resolved) is resolved
    assert next_uncleared_mandatory_checkpoint(facts(), order, resolver=lambda cp: checkpoint("g", party=())) is None


def poll(prefetcher, calls, **overrides):
    arguments = dict(
        enabled=True,
        campaign_facts=facts(),
        party_provider=lambda: ["mon"],
        assess=lambda cp, party, expected_exp=None: calls.append((cp.checkpoint_id, tuple(party), expected_exp)),
        checkpoints=[checkpoint("grunt", fact="g")],
        expected_exp=lambda cp: 123,
    )
    arguments.update(overrides)
    return prefetcher.poll(**arguments)


def test_the_assessment_is_requested_with_the_gates_own_arguments_and_throttled():
    now = [0.0]
    prefetcher = ReadinessPrefetcher(interval_seconds=3.0, clock=lambda: now[0])
    calls = []
    assert poll(prefetcher, calls).checkpoint_id == "grunt"
    assert calls == [("grunt", ("mon",), 123)]
    now[0] = 1.0
    assert poll(prefetcher, calls) is None  # too soon
    now[0] = 3.5
    assert poll(prefetcher, calls) is not None and len(calls) == 2


def test_nothing_is_requested_when_background_assessment_is_off_or_there_is_no_party():
    calls = []
    assert poll(ReadinessPrefetcher(), calls, enabled=False) is None
    assert poll(ReadinessPrefetcher(), calls, party_provider=lambda: []) is None
    assert calls == []


def test_a_failing_request_never_raises_into_the_controller():
    def boom(cp, party, expected_exp=None):
        raise RuntimeError("unreadable party")

    prefetcher = ReadinessPrefetcher()
    assert poll(prefetcher, [], assess=boom) is None
    assert prefetcher.requests == 0


def test_a_prefetch_leaves_the_gate_a_cached_answer_and_never_blocks(monkeypatch):
    """The gate's own call, made after the prefetch finished, is a cache hit: no search, no pending wait."""

    import time

    from modules import trainer_readiness as tr
    from modules.battle_readiness import BattleReadiness, BattleReadinessStatus
    from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon

    grunt = TrainerCheckpoint(
        "test:grunt", (24, 11), "trainer:grunt", "Grunt", (TrainerPokemon("Poochyena", 9, ("Tackle",)),), mandatory=True
    )
    live = SimpleNamespace(is_egg=False, current_hp=20, name="Torchic")
    searches = []

    def slow_assess(checkpoint, members, **kwargs):
        searches.append(checkpoint.checkpoint_id)
        time.sleep(0.15)
        return BattleReadiness(checkpoint.checkpoint_id, BattleReadinessStatus.READY, reason="settled")

    member = SimpleNamespace(
        species="Torchic",
        level=9,
        max_hp=30,
        speed=12,
        moves=(),
        current_hp=20,
        stats=SimpleNamespace(),
        name="Torchic",
    )
    monkeypatch.setattr(tr, "live_members_with_exact_stats", lambda party: [member])
    monkeypatch.setattr(tr, "assess_trainer_checkpoint", slow_assess)
    monkeypatch.setattr(tr, "BACKGROUND_ASSESSMENT", True)
    tr.clear_live_assessment_cache()
    tr._assessment_futures.clear()

    prefetcher = ReadinessPrefetcher()
    started = time.monotonic()
    requested = prefetcher.poll(
        enabled=tr.BACKGROUND_ASSESSMENT,
        campaign_facts=facts(),
        party_provider=lambda: [live],
        assess=tr.assess_live_trainer_checkpoint,
        checkpoints=[grunt],
        expected_exp=lambda cp: 77,
    )
    assert requested is grunt and time.monotonic() - started < 0.1  # the request itself did not wait for the search
    deadline = time.monotonic() + 5
    gate = tr.assess_live_trainer_checkpoint(grunt, [live], expected_exp=77)
    while gate.reason == tr.PENDING_REASON and time.monotonic() < deadline:
        time.sleep(0.02)
        gate = tr.assess_live_trainer_checkpoint(grunt, [live], expected_exp=77)
    assert gate.reason == "settled"
    count = len(searches)
    assert tr.assess_live_trainer_checkpoint(grunt, [live], expected_exp=77).reason == "settled"  # now a plain hit
    assert len(searches) == count == 1
    tr.clear_live_assessment_cache()
