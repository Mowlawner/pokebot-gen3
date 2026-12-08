"""The faint bound of a first-encounter capture follows how much boss coverage the catch would add (runs 44, 46, 47 burned three first encounters at 3.5%)."""

from types import SimpleNamespace

from modules.battle_capture_planner import CaptureConfig
from modules.nuzlocke import capture_value as value


class _Type:
    """A tiny type chart: Water > Rock, Flying > Fighting, everything else neutral."""

    CHART = {("Water", "Rock"): 2.0, ("Flying", "Fighting"): 2.0, ("Fire", "Rock"): 0.5}

    def __init__(self, name):
        self.name = name
        self.index = name

    def get_effectiveness_against(self, other):
        return self.CHART.get((self.name, other.name), 1.0)


WATER, FLYING, FIRE, NORMAL = _Type("Water"), _Type("Flying"), _Type("Fire"), _Type("Normal")
ROCK, FIGHTING = _Type("Rock"), _Type("Fighting")
ROXANNE = [(ROCK,), (ROCK,), (ROCK,)]
BRAWLY = [(FIGHTING,), (FIGHTING,)]


def test_a_catch_that_closes_the_gap_earns_the_ceiling():
    assert value.coverage_gain(ROXANNE, (NORMAL, FIRE), (WATER,)) == 1.0
    assert value.faint_bound_for(1.0) == value.CEILING_FAINT_BOUND


def test_a_catch_adds_nothing_when_the_party_already_covers_the_boss():
    """Taillow's Peck is already Flying: a Meditite would add no coverage against Brawly, so the bound stays at its base."""

    assert value.coverage_gain(BRAWLY, (FLYING,), (FLYING,)) == 0.0
    assert value.faint_bound_for(0.0) == value.BASE_FAINT_BOUND


def test_partial_coverage_gives_a_partial_bound():
    boss = [(ROCK,), (FIGHTING,)]
    gain = value.coverage_gain(boss, (WATER,), (FLYING,))
    assert gain == 0.5
    assert value.BASE_FAINT_BOUND < value.faint_bound_for(gain) < value.CEILING_FAINT_BOUND


def test_no_boss_roster_means_no_gain():
    assert value.coverage_gain([], (FIRE,), (WATER,)) == 0.0


def test_only_damaging_moves_count_as_coverage():
    mon = SimpleNamespace(
        moves=[
            SimpleNamespace(move=SimpleNamespace(base_power=0, type=WATER)),
            SimpleNamespace(move=SimpleNamespace(base_power=40, type=FLYING)),
        ]
    )
    assert value.damaging_move_types([mon]) == (FLYING,)


def test_the_capture_config_never_lowers_the_planners_own_bound(monkeypatch):
    monkeypatch.setattr(value, "live_faint_bound", lambda name: (0.02, "x"))
    config = value.config_for_capture(SimpleNamespace(opponent_name="Wingull"), CaptureConfig())
    assert config.max_active_faint_probability == CaptureConfig().max_active_faint_probability


def test_the_capture_config_raises_the_bound_for_a_valuable_catch(monkeypatch):
    monkeypatch.setattr(value, "live_faint_bound", lambda name: (0.08, "closes the gap"))
    config = value.config_for_capture(SimpleNamespace(opponent_name="Wingull"), CaptureConfig())
    assert config.max_active_faint_probability == 0.08


def test_the_capture_config_falls_back_when_the_boss_is_unknown(monkeypatch):
    monkeypatch.setattr(value, "live_faint_bound", lambda name: None)
    assert value.config_for_capture(SimpleNamespace(opponent_name="Wingull"), CaptureConfig()) == CaptureConfig()
