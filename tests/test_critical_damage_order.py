"""A critical hit doubles the damage before STAB and type effectiveness (``Cmd_damagecalc`` then ``Cmd_typecalc``), so rounding differs from doubling last."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_strategies import _util
from modules.battle_strategies._util import BattleStrategyUtil
from modules.pokemon import get_type_by_name


def _calc(critical):
    flying, grass = get_type_by_name("Flying"), get_type_by_name("Grass")
    attacker = SimpleNamespace(types=(flying,), ability=SimpleNamespace(name="Keen Eye"), status_temporary=())
    defender = SimpleNamespace(types=(grass,), ability=SimpleNamespace(name="Effect Spore"), status_temporary=())
    move = SimpleNamespace(name="Peck", effect="HIT", is_sound_move=False)
    with (
        patch.object(BattleStrategyUtil, "_calculate_base_move_damage", return_value=3),
        patch.object(_util, "_get_move_type_and_power", return_value=(flying, 35)),
        patch.object(_util.variable_damage, "fixed_damage", return_value=None),
        patch.object(_util.variable_damage, "attacker_power", return_value=None),
        patch.object(_util.variable_damage, "power_range", return_value=None),
    ):
        return BattleStrategyUtil.calculate_move_damage_range(
            object.__new__(BattleStrategyUtil), move, attacker, defender, is_critical_hit=critical
        )


def test_a_critical_hit_is_doubled_before_stab_and_effectiveness():
    """Base 3, STAB, super effective: 3 -> 4 -> 8 normally; as a critical 3 -> 6 -> 9 -> 18 (not 16). Run 115348: a 17 HP Shroomish died to it."""

    assert _calc(False).max == 8
    assert _calc(True).max == 18


def test_focus_energy_raises_the_critical_chance_the_rom_way():
    from modules.battle_state import TemporaryStatus

    peck = SimpleNamespace(effect="HIT")
    slash = SimpleNamespace(effect="HIGH_CRITICAL")
    focused = SimpleNamespace(status_temporary=(TemporaryStatus.FocusEnergy,))
    calm = SimpleNamespace(status_temporary=())
    assert BattleStrategyUtil.critical_hit_chance(peck, calm) == 1 / 16
    assert BattleStrategyUtil.critical_hit_chance(peck, focused) == 1 / 4
    assert BattleStrategyUtil.critical_hit_chance(slash, calm) == 1 / 8
    assert BattleStrategyUtil.critical_hit_chance(slash, focused) == 1 / 3
    assert BattleStrategyUtil.critical_hit_chance(slash) == 1 / 8  # old one-argument callers
