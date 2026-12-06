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
    assert CampaignRulesConfig.from_names((), intro_rival_loss_counts_as_death=False).intro_rival_loss_counts_as_death is False
    assert NuzlockeRules(intro_rival_loss_counts_as_death=False).intro_rival_loss_counts_as_death is False


def test_default_keeps_every_event():
    events = [_faint(), WhiteoutOccurred(11, run_ending=True)]
    kept = _runtime(True)._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.known(False)), events)
    assert kept == events


def test_option_off_drops_the_faint_in_the_intro_rival_battle_and_makes_the_whiteout_continue():
    runtime = _runtime(False)
    kept = runtime._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.known(False)), [_faint()])
    assert kept == []
    after = runtime._without_exempt_intro_rival_faints(_snapshot(trainer=False), _facts(Fact.known(True)), [WhiteoutOccurred(11, run_ending=True)])
    assert after == [WhiteoutOccurred(11, run_ending=False)]
    # the exemption is consumed: a later whiteout is an ordinary one
    later = runtime._without_exempt_intro_rival_faints(_snapshot(trainer=False), _facts(Fact.known(True)), [WhiteoutOccurred(99, run_ending=True)])
    assert later == [WhiteoutOccurred(99, run_ending=True)]


def test_option_off_never_exempts_other_battles_or_unknown_facts():
    runtime = _runtime(False)
    faint = _faint()
    # a wild battle, a trainer battle after the rival, a fact that is unknown, and a faint outside battle are all ordinary deaths
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=False), _facts(Fact.known(False)), [faint]) == [faint]
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.known(True)), [faint]) == [faint]
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.unknown()), [faint]) == [faint]
    poison = _faint("poison")
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=True), _facts(Fact.known(False)), [poison]) == [poison]
    ordinary_whiteout = WhiteoutOccurred(5, run_ending=True)
    assert runtime._without_exempt_intro_rival_faints(_snapshot(trainer=False), _facts(Fact.known(True)), [ordinary_whiteout]) == [ordinary_whiteout]


def test_lab_loss_declares_the_run_lost_only_when_it_counts(monkeypatch):
    from modules.context import context
    from modules.nuzlocke import frlg_scenes

    class Runtime:
        def __init__(self, counts):
            self.rule_config = CampaignRulesConfig(intro_rival_loss_counts_as_death=counts)
            self.declared = []

        def declare_run_lost(self, reason):
            self.declared.append(reason)

    for counts, expected in ((True, ["lab_rival_lost"]), (False, [])):
        runtime = Runtime(counts)
        monkeypatch.setattr(context, "nuzlocke_runtime", runtime, raising=False)
        frlg_scenes._lab_rival_lost()
        assert runtime.declared == expected
