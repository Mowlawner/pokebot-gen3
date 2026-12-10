"""``intro_rival_loss_counts_as_death``: the first rival's faints are deaths by default; set false they (and the whiteout after them) are ignored."""

from types import SimpleNamespace

from modules.config.schemas_v1 import NuzlockeRules
from modules.nuzlocke.campaign_state import Fact
from modules.nuzlocke.events import PokemonFainted, WhiteoutOccurred
from modules.nuzlocke.rule_config import CampaignRulesConfig
from modules.nuzlocke.runtime import NuzlockeRuntime


def _runtime(counts: bool) -> NuzlockeRuntime:
    return NuzlockeRuntime(rule_config=CampaignRulesConfig(intro_rival_loss_counts_as_death=counts))


def _faint(cause: str = "battle") -> PokemonFainted:
    return PokemonFainted(10, 0, "Mudkip", "Kai", 1234, cause)


def _snapshot(*, trainer: bool):
    return SimpleNamespace(battle=SimpleNamespace(is_trainer=trainer) if trainer is not None else None)


def _facts(complete):
    return SimpleNamespace(intro_rival_battle_complete=complete)


def test_the_loss_counts_as_a_death_by_default_everywhere():
    assert CampaignRulesConfig().intro_rival_loss_counts_as_death is True
    assert NuzlockeRules().intro_rival_loss_counts_as_death is True
    assert CampaignRulesConfig.from_names(()).intro_rival_loss_counts_as_death is True
    assert (
        CampaignRulesConfig.from_names((), intro_rival_loss_counts_as_death=False).intro_rival_loss_counts_as_death
        is False
    )
    assert NuzlockeRules(intro_rival_loss_counts_as_death=False).intro_rival_loss_counts_as_death is False


def test_default_keeps_every_event():
    events = [_faint(), WhiteoutOccurred(11, run_ending=True)]
    kept = _runtime(True)._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.known(False)), events)
    assert kept == events


def test_option_off_drops_the_faint_in_the_intro_rival_battle_and_makes_the_whiteout_continue():
    runtime = _runtime(False)
    kept = runtime._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.known(False)), [_faint()])
    assert kept == []
    after = runtime._without_exempt_intro_rival_faints(
        _snapshot(trainer=False), _facts(Fact.known(True)), [WhiteoutOccurred(11, run_ending=True)]
    )
    assert after == [WhiteoutOccurred(11, run_ending=False)]
    # the exemption is consumed: a later whiteout is an ordinary one
    later = runtime._without_exempt_intro_rival_faints(
        _snapshot(trainer=False), _facts(Fact.known(True)), [WhiteoutOccurred(99, run_ending=True)]
    )
    assert later == [WhiteoutOccurred(99, run_ending=True)]


def test_option_off_never_exempts_other_battles_or_unknown_facts():
    runtime = _runtime(False)
    faint = _faint()
    # a wild battle, a trainer battle after the rival, a fact that is unknown, and a faint outside battle are all ordinary deaths
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=False), _facts(Fact.known(False)), [faint]) == [
        faint
    ]
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.known(True)), [faint]) == [
        faint
    ]
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.unknown()), [faint]) == [
        faint
    ]
    poison = _faint("poison")
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.known(False)), [poison]) == [
        poison
    ]
    ordinary_whiteout = WhiteoutOccurred(5, run_ending=True)
    assert runtime._without_exempt_intro_rival_faints(
        _snapshot(trainer=False), _facts(Fact.known(True)), [ordinary_whiteout]
    ) == [ordinary_whiteout]


def _ended(outcome="Lost", *, trainer=True):
    from modules.nuzlocke.events import BattleEnded

    return BattleEnded(20, outcome, ("IsTrainer",), trainer, not trainer, False)


def test_a_lost_intro_rival_ends_the_run_only_when_it_counts():
    for counts, expected in ((True, "intro_rival_lost"), (False, None)):
        runtime = _runtime(counts)
        runtime._end_the_run_on_a_lost_intro_rival(_facts(Fact.known(False)), [_ended()])
        assert runtime._forced_failure_reason == expected


def test_only_a_lost_trainer_battle_before_the_intro_rival_is_complete_ends_the_run():
    for facts, event in (
        (_facts(Fact.known(False)), _ended("Won")),
        (_facts(Fact.known(False)), _ended("Lost", trainer=False)),  # a wild battle
        (_facts(Fact.known(True)), _ended()),  # a later trainer
        (_facts(Fact.unknown()), _ended()),  # an unknown fact never decides
    ):
        runtime = _runtime(True)
        runtime._end_the_run_on_a_lost_intro_rival(facts, [event])
        assert runtime._forced_failure_reason is None
