from types import SimpleNamespace

from modules import variable_damage
from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_readiness import _damage_range, _trainer_battler


def test_low_kick_is_not_modelled_as_a_placeholder_hit():
    machop = _trainer_battler("Machop", 10)
    treecko = _trainer_battler("Treecko", 12)
    low_kick = get_move_by_name("Low Kick")
    minimum, maximum, _ = _damage_range(low_kick, machop, treecko)
    # Treecko weighs 5 kg (power 20); the placeholder power of 1 did ~2 damage.
    placeholder = SimpleNamespace(**{**vars(low_kick), "base_power": 1, "effect": "NONE"})
    assert maximum > 2 * _damage_range(placeholder, machop, treecko)[1]
    assert minimum >= 1


def test_fixed_damage_moves_resolve_by_effect_not_display_name():
    attacker = SimpleNamespace(level=17)
    defender = SimpleNamespace(level=10, current_hp=40, stats=SimpleNamespace(hp=40))
    assert variable_damage.fixed_damage(get_move_by_name("Sonicboom"), attacker, defender) == (20, 20)
    assert variable_damage.fixed_damage(get_move_by_name("Dragon Rage"), attacker, defender) == (40, 40)
    assert variable_damage.fixed_damage(get_move_by_name("Seismic Toss"), attacker, defender) == (17, 17)
    assert variable_damage.fixed_damage(get_move_by_name("Psywave"), attacker, defender) == (17, 25)
    assert variable_damage.fixed_damage(get_move_by_name("Super Fang"), attacker, defender) == (20, 20)
    assert variable_damage.fixed_damage(get_move_by_name("Fissure"), attacker, defender) == (40, 40)
    assert variable_damage.fixed_damage(get_move_by_name("Tackle"), attacker, defender) is None


def test_ohko_fails_against_a_higher_level_target():
    attacker = SimpleNamespace(level=5)
    defender = SimpleNamespace(level=10, current_hp=40, stats=SimpleNamespace(hp=40))
    assert variable_damage.fixed_damage(get_move_by_name("Fissure"), attacker, defender) == (0, 0)


def test_low_kick_uses_the_target_species_weight_when_known():
    machop = _trainer_battler("Machop", 10)
    low_kick = get_move_by_name("Low Kick")
    light = _damage_range(low_kick, machop, _trainer_battler("Treecko", 12))  # 5 kg -> power 20
    heavy = _damage_range(low_kick, machop, _trainer_battler("Groudon", 12))  # 950 kg -> power 120
    assert light[0] == light[1] or light[1] < heavy[1]
    assert light[1] < heavy[1]
    assert variable_damage.low_kick_power(50) == 20
    assert variable_damage.low_kick_power(195) == 40
    assert variable_damage.low_kick_power(9500) == 120


def test_trainer_battle_opponent_falls_back_to_the_ruby_symbol(monkeypatch):
    from modules import memory

    def fake_read_symbol(name, offset=0, size=0):
        if name == "gTrainerBattleOpponent_A":
            raise RuntimeError("Unknown symbol")
        assert name == "gTrainerBattleOpponent"
        return (322).to_bytes(2, "little")

    monkeypatch.setattr(memory, "read_symbol", fake_read_symbol)
    assert memory.read_trainer_battle_opponent() == 322
