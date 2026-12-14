import math
from dataclasses import replace
from typing import TYPE_CHECKING

from modules.battle_state import (
    BattlePokemon,
    BattleState,
    Weather,
    TemporaryStatus,
    BattleType,
)
from modules import variable_damage
from modules.battle_strategies import TurnAction
from modules.context import context
from modules.items import ItemHoldEffect, get_item_bag, get_item_by_name
from modules.memory import get_event_flag, read_symbol
from modules.pokemon import (
    StatusCondition,
    Pokemon,
    LearnedMove,
    get_type_by_name,
    get_ability_by_name,
)
from modules.pokemon_party import get_party
from modules.battle_strategies.switch_evaluator import (
    SwitchCandidateFacts,
    SwitchEvaluationContext,
    get_switch_policy,
    rank_switch_candidates,
)

if TYPE_CHECKING:
    from modules.pokemon import Move, Type


class DamageRange:
    min: int
    max: int

    def __init__(self, min_damage: int, max_damage: int | None = None):
        self.min = min_damage
        self.max = max_damage if max_damage is not None else min_damage


def _get_move_type_and_power(move: "Move", pokemon: "BattlePokemon", defender=None) -> tuple["Type", int]:
    if move.effect == "HIDDEN_POWER":
        return pokemon.hidden_power_type, pokemon.hidden_power_damage
    exact = variable_damage.attacker_power(move, pokemon)
    if exact is not None:
        return move.type, exact
    bounds = variable_damage.power_range(move, defender)
    if bounds is not None:
        # Hidden-state power (Low Kick weight, Flail HP, ...): the placeholder
        # table value is meaningless, so use the ceiling and let the caller
        # scale the minimum from the floor.
        return move.type, bounds[1]
    else:
        return move.type, move.base_power


def _calculate_modified_stat(original_stat: int, modifier_level: int) -> int:
    return original_stat * (10 + max(0, modifier_level) * 5) // (10 + abs(min(0, modifier_level)) * 5)


def _percentage(value: int, percent: int) -> int:
    return (percent * value) // 100


class BattleStrategyUtil:
    def __init__(self, battle_state: "BattleState"):
        self._battle_state = battle_state

    @staticmethod
    def _active_party_indices(battle_state: BattleState | None) -> frozenset[int]:
        """Return party slots currently deployed on the player's side."""

        if battle_state is None:
            return frozenset()

        own_side = getattr(battle_state, "own_side", None)
        return frozenset(
            party_index
            for battler in (
                getattr(own_side, "left_battler", None),
                getattr(own_side, "right_battler", None),
            )
            if battler is not None and (party_index := getattr(battler, "party_index", None)) is not None
        )

    def get_escape_chance(self) -> float:
        """
        Calculates the likelihood of an attempt to flee the battle will succeed.

        This only counts for the 'Run Away' battle option, not for other ways of escaping
        (using a Poké Doll, using Teleport, ...)

        :return: A number between 0 and 1, with 0 meaning that escaping is impossible.
        """

        # Cannot run from trainer battles or R/S/E's first battle (Birch will complain)
        if BattleType.Trainer in self._battle_state.type or BattleType.FirstBattle in self._battle_state.type:
            return 0

        # Smoke Ball check
        battler = self._battle_state.own_side.active_battler
        if battler.held_item is not None and battler.held_item.hold_effect is ItemHoldEffect.CanAlwaysRunAway:
            return 1

        if battler.ability.name == "Run Away":
            return 1

        if (
            TemporaryStatus.Rooted in battler.status_temporary
            or TemporaryStatus.Wrapped in battler.status_temporary
            or TemporaryStatus.EscapePrevention in battler.status_temporary
        ):
            return 0

        opponent = self._battle_state.opponent.active_battler
        if self._battle_state.opponent.has_ability(get_ability_by_name("Shadow Tag")):
            return 0

        if (
            self._battle_state.opponent.has_ability(get_ability_by_name("Arena Trap"))
            and get_type_by_name("Flying") not in battler.types
            and battler.ability.name != "Levitate"
        ):
            return 0

        if opponent.ability.name == "Magnet Pull" and get_type_by_name("Steel") in battler.types:
            return 0

        if opponent.stats.speed < battler.stats.speed:
            return 1

        escape_attempts = self.get_escape_attempts()
        escape_chance = ((battler.stats.speed * 128) // opponent.stats.speed + (escape_attempts * 30)) % 256
        return escape_chance / 255

    @staticmethod
    def get_escape_attempts() -> int:
        """Return the current Gen III Run Away attempt counter."""

        if context.rom.is_rs:
            return context.emulator.read_bytes(0x0201_6078, length=1)[0]
        return read_symbol("gBattleStruct", offset=0x4C, size=1)[0]

    def get_best_escape_method(self) -> tuple[TurnAction, any] | None:
        """
        :return: A turn action for escaping, or None if escaping is impossible.
        """

        escape_chance = self.get_escape_chance()
        if escape_chance == 1:
            return TurnAction.run_away()

        # Use Poké Doll or Fluffy Tail if available
        if escape_chance < 0.9:
            item_bag = get_item_bag()
            if item_bag.quantity_of(get_item_by_name("Poké Doll")) > 0:
                return TurnAction.use_item(get_item_by_name("Poké Doll"))
            elif item_bag.quantity_of(get_item_by_name("Fluffy Tail")) > 0:
                return TurnAction.use_item(get_item_by_name("Fluffy Tail"))

        # If escape odds are low enough, try escaping using a move
        battler = self._battle_state.own_side.active_battler
        opponent = self._battle_state.opponent.active_battler
        if 0 < escape_chance < 0.5:
            # Prefer Teleport as that might be quicker
            for index in range(len(battler.moves)):
                if battler.moves[index].move.name == "Teleport":
                    return TurnAction.use_move(index)

            # Whirlwind and Roar
            if opponent.ability.name != "Suction Cups" and TemporaryStatus.Rooted not in opponent.status_temporary:
                for index in range(len(battler.moves)):
                    if battler.moves[index].move.effect == "ROAR":
                        return TurnAction.use_move(index)

        # Only try to escape if it's not impossible
        if escape_chance > 0:
            return TurnAction.run_away()

        return None

    def can_switch(self) -> bool:
        """
        :return: True if switching Pokémon is allowed at this point, False if it is impossible.
        """
        battler = self._battle_state.own_side.active_battler
        if (
            TemporaryStatus.Wrapped in battler.status_temporary
            or TemporaryStatus.EscapePrevention in battler.status_temporary
            or TemporaryStatus.Rooted in battler.status_temporary
        ):
            return False

        if self._battle_state.opponent.has_ability(get_ability_by_name("Shadow Tag")):
            return False

        if (
            self._battle_state.opponent.has_ability(get_ability_by_name("Arena Trap"))
            and get_type_by_name("Flying") not in battler.types
            and battler.ability.name != "Levitate"
        ):
            return False

        if (
            self._battle_state.opponent.has_ability(get_ability_by_name("Magnet Pull"))
            and get_type_by_name("Steel") in battler.types
        ):
            return False

        return True

    def calculate_move_damage_range(
        self,
        move: "Move",
        attacker: "Pokemon | BattlePokemon",
        defender: "BattlePokemon",
        is_critical_hit: bool = False,
    ) -> DamageRange:
        # Bide's immediate action has no base-power damage. Its stateful
        # stored-damage release is modeled by expectiminimax, where the
        # accumulated HP loss and lock state are available.
        if (
            str(getattr(move, "name", "") or "").strip().casefold() == "bide"
            or str(getattr(move, "effect", "") or "").strip().upper() == "BIDE"
        ):
            return DamageRange(0, 0)
        defender_types = defender.species.types if isinstance(defender, Pokemon) else defender.types
        attacker_types = attacker.species.types if isinstance(attacker, Pokemon) else attacker.types

        damage = self._calculate_base_move_damage(move, attacker, defender, is_critical_hit)

        move_type, move_power = _get_move_type_and_power(move, attacker, defender)

        if defender.ability.name == "Levitate" and move_type.name == "Ground":
            damage = 0

        if defender.ability.name == "Wonder Guard":
            super_effective = False
            for defender_type in defender_types:
                if move_type.get_effectiveness_against(defender_type) > 1:
                    super_effective = True
                    break
            if not super_effective:
                damage = 0

        if defender.ability.name == "Soundproof" and move.is_sound_move:
            damage = 0

        if defender.ability.name == "Volt Absorb" and move_type.name == "Electric":
            damage = 0

        if defender.ability.name == "Water Absorb" and move_type.name == "Water":
            damage = 0

        if defender.ability.name == "Flash Fire" and move_type.name == "Fire":
            damage = 0

        if damage == 0:
            return DamageRange(0)

        # The game doubles for a critical hit (and for Charge) in ``Cmd_damagecalc``, right after the base damage and BEFORE ``Cmd_typecalc``
        # applies STAB and type effectiveness. The order matters through integer rounding: base 3 at STAB and super effective is
        # 3 -> 4 -> 8 (16 as a critical if doubled last) but 3 -> 6 -> 9 -> 18 in the game. Run 115348 read a 17 HP Shroomish as safe from a
        # critical Peck whose true maximum was 18.
        if is_critical_hit:
            damage *= 2

        if (
            isinstance(attacker, BattlePokemon)
            and TemporaryStatus.ChargedUp in attacker.status_temporary
            and move_type.name == "Electric"
        ):
            damage *= 2

        # Same-type Attack Bonus
        if move_type in attacker_types:
            damage = _percentage(damage, 150)

        # Type effectiveness
        for defender_type in defender_types:
            damage = _percentage(damage, int(100 * move_type.get_effectiveness_against(defender_type)))

        # A type immunity is a real zero-damage result.  Do this before the
        # ordinary minimum-damage clamp and before fixed-damage move handling;
        # otherwise an immune move is misreported as dealing at least one HP
        # and capture planning can keep selecting it forever.
        if damage == 0:
            return DamageRange(0)

        fixed = variable_damage.fixed_damage(move, attacker, defender)
        if fixed is not None:
            return DamageRange(*fixed)

        # todo: Helping Hand

        minimum = max(1, _percentage(damage, 85))
        bounds = (
            None
            if variable_damage.attacker_power(move, attacker) is not None
            else variable_damage.power_range(move, defender)
        )
        if bounds is not None:
            minimum = max(1, _percentage(damage * bounds[0] // bounds[1], 85))
        return DamageRange(minimum, damage)

    def get_strongest_move_against(self, pokemon: "Pokemon | BattlePokemon", opponent: "BattlePokemon") -> int | None:
        """
        Determines the strongest move that a Pokémon can use against an opponent.
        Supports both `Pokemon` and `BattlePokemon` for the ally parameter.
        Raises BotModeError if no usable moves are found.
        """
        # Retrieve moves based on the type of the Pokémon object
        moves = [move for move in pokemon.moves if move is not None]

        move_strengths = []
        for learned_move in moves:
            if learned_move.move.name in context.config.battle.banned_moves:
                move_strengths.append(-1)
                continue
            move = learned_move.move
            if learned_move.pp == 0 or (isinstance(pokemon, BattlePokemon) and pokemon.disabled_move is move):
                move_strengths.append(-1)
            else:
                move_strengths.append(self.calculate_move_damage_range(move, pokemon, opponent).max)

        max_strength = max(move_strengths)
        if max_strength <= 0:
            return None

        strongest_move = move_strengths.index(max_strength)
        return strongest_move

    def calculate_catch_success_chance(
        self,
        battle_state: "BattleState",
        ball_multiplier: float = 1,
        *,
        current_hp: int | None = None,
        status: StatusCondition | None = None,
    ) -> float:
        """Estimate one-ball capture probability for the current or a hypothetical state.

        Capture action selection uses this same Gen III-style calculation for
        each possible post-move HP state.  Keeping the hypothetical values
        here prevents the strategy from approximating catch odds with an
        unrelated threshold.
        """
        opponent = battle_state.opponent.active_battler

        total_hp = max(0, int(getattr(opponent, "total_hp", opponent.current_hp)))
        current_hp = opponent.current_hp if current_hp is None else max(0, current_hp)
        status = getattr(opponent, "status_permanent", StatusCondition.Healthy) if status is None else status
        if current_hp <= 0 or total_hp <= 0:
            return 0.0

        if status in (StatusCondition.Sleep, StatusCondition.Freeze):
            status_multiplier = 2
        elif status in (
            StatusCondition.Paralysis,
            StatusCondition.Poison,
            StatusCondition.Burn,
        ):
            status_multiplier = 1.5
        elif status is StatusCondition.BadPoison and not context.rom.is_rs:
            # Due to a programming oversight in Ruby/Sapphire, the BadPoison state (which inflicts higher
            # damage compared to 'regular' poison) is not considered for the status multiplier when catching.
            status_multiplier = 1.5
        else:
            status_multiplier = 1

        catch_rate = getattr(getattr(opponent, "species", None), "catch_rate", None)
        if catch_rate is None or catch_rate <= 0:
            return 0.0
        odds = catch_rate
        odds *= ball_multiplier * 10
        odds //= 10
        odds *= 3 * total_hp - 2 * current_hp
        odds //= 3 * total_hp
        odds *= status_multiplier * 10
        odds //= 10
        if odds <= 0:
            return 0.0

        shake_success_probability = (1048560 // int(math.sqrt(int(math.sqrt(16711680 // odds))))) / 65536
        return shake_success_probability**4

    def _calculate_base_move_damage(
        self,
        move: "Move",
        attacker: "BattlePokemon",
        defender: "BattlePokemon",
        is_critical_hit: bool = False,
    ):
        # It is possible for the player to attack themselves (in double battles), so these
        # two things are not mutually exclusive and thus need to be checked separately.
        if attacker in self._battle_state.own_side:
            attacker_side = self._battle_state.own_side
            attacker_is_player = True
            attacker_partner = self._battle_state.own_side.partner_for(attacker)
        else:
            attacker_side = self._battle_state.opponent
            attacker_is_player = False
            attacker_partner = self._battle_state.opponent.partner_for(attacker)

        if defender in self._battle_state.own_side:
            defender_side = self._battle_state.own_side
            defender_is_player = True
            defender_partner = self._battle_state.own_side.partner_for(defender)
        else:
            defender_side = self._battle_state.opponent
            defender_is_player = False
            defender_partner = self._battle_state.opponent.partner_for(defender)

        move_type, move_power = _get_move_type_and_power(move, attacker, defender)

        if move_power == 0:
            return 0

        attack = attacker.stats.attack
        defence = defender.stats.defence
        special_attack = attacker.stats.special_attack
        special_defence = defender.stats.special_defence

        # There's something going on with Enigma Berries in the game code which I can't
        # be bothered to figure out. Enigma Berries aren't supported.

        if attacker.ability.name in ("Pure Power", "Huge Power"):
            attack *= 2

        # Badge Boosts
        if get_event_flag("BADGE01_GET") and attacker_is_player:
            attack = _percentage(attack, 110)
        if get_event_flag("BADGE05_GET") and defender_is_player:
            defence = _percentage(defence, 110)
        if get_event_flag("BADGE07_GET") and attacker_is_player:
            special_attack = _percentage(special_attack, 110)
        if get_event_flag("BADGE08_GET") and defender_is_player:
            special_defence = _percentage(special_defence, 110)

        # Held Item effects
        if attacker.held_item is not None:
            item = attacker.held_item
            if (
                item.hold_effect.value.endswith("_power")
                and item.hold_effect.value[0:-6].lower() == move_type.name.lower()
            ):
                if move_type.is_physical:
                    attack = _percentage(attack, 100 + item.parameter)
                else:
                    special_attack = _percentage(special_attack, 100 + item.parameter)

            if item.hold_effect is ItemHoldEffect.ChoiceBand:
                attack = _percentage(attack, 150)
            if item.hold_effect is ItemHoldEffect.SoulDew and attacker.species.name in ("Latias", "Latios"):
                special_attack = _percentage(special_attack, 150)
            if item.hold_effect is ItemHoldEffect.DeepSeaTooth and attacker.species.name == "Clamperl":
                special_attack *= 2
            if item.hold_effect is ItemHoldEffect.LightBall and attacker.species.name == "Pikachu":
                special_attack *= 2
            if item.hold_effect is ItemHoldEffect.ThickClub and attacker.species.name in ("Cubone", "Marowak"):
                attack *= 2

        if defender.held_item is not None:
            item = defender.held_item
            if item.hold_effect is ItemHoldEffect.SoulDew and defender.species.name in ("Latias", "Latios"):
                special_defence = _percentage(special_defence, 150)
            if item.hold_effect is ItemHoldEffect.DeepSeaScale and defender.species.name == "Clamperl":
                special_defence *= 2
            if item.hold_effect is ItemHoldEffect.MetalPowder and defender.species.name == "Ditto":
                defence *= 2

        # Abilities
        if isinstance(attacker, Pokemon):
            attacker_status = attacker.status_condition
        else:
            attacker_status = attacker.status_permanent

        if isinstance(defender, Pokemon):
            defender_status = defender.status_condition
        else:
            defender_status = defender.status_permanent

        if defender.ability.name == "Thick Fat" and move_type.name in ("Fire", "Ice"):
            special_attack //= 2
        if attacker.ability.name == "Hustle":
            attack = _percentage(attack, 150)
        if attacker_partner is not None:
            if attacker.ability.name == "Plus" and attacker_partner.ability.name == "Minus":
                special_attack = _percentage(special_attack, 150)
            if attacker.ability.name == "Minus" and attacker_partner.ability.name == "Plus":
                special_attack = _percentage(special_attack, 150)
        if attacker.ability.name == "Guts" and attacker_status is not StatusCondition.Healthy:
            attack = _percentage(attack, 150)
        if defender.ability.name == "Marvel Scale" and attacker_status is not StatusCondition.Healthy:
            defence = _percentage(defence, 150)

        # todo:
        # if (type == TYPE_ELECTRIC && AbilityBattleEffects(ABILITYEFFECT_FIELD_SPORT, 0, 0, ABILITYEFFECT_MUD_SPORT, 0))
        #     gBattleMovePower /= 2;
        # if (type == TYPE_FIRE && AbilityBattleEffects(ABILITYEFFECT_FIELD_SPORT, 0, 0, ABILITYEFFECT_WATER_SPORT, 0))
        #     gBattleMovePower /= 2;

        if attacker.current_hp <= (attacker.total_hp // 3):
            if (
                (move_type.name == "Grass" and attacker.ability.name == "Overgrow")
                or (move_type.name == "Fire" and attacker.ability.name == "Blaze")
                or (move_type.name == "Water" and attacker.ability.name == "Torrent")
                or (move_type.name == "Bug" and attacker.ability.name == "Swarm")
            ):
                move_power = _percentage(move_power, 150)

        if move.effect == "EXPLOSION":
            defence //= 2

        damage = 0

        if move_type.is_physical:
            if isinstance(attacker, BattlePokemon):
                if is_critical_hit and attacker.stats_modifiers.attack <= 0:
                    damage = attack
                else:
                    damage = _calculate_modified_stat(attack, attacker.stats_modifiers.attack)
            else:
                damage = attack

            damage *= move_power
            damage *= 2 * attacker.level // 5 + 2

            if isinstance(defender, BattlePokemon):
                if is_critical_hit and defender.stats_modifiers.defence > 0:
                    damage //= defence
                else:
                    damage //= _calculate_modified_stat(defence, defender.stats_modifiers.defence)
            else:
                damage //= defence

            damage //= 50

            # Burn cuts attack in half
            if attacker_status is StatusCondition.Burn:
                damage //= 2

            # Reflect
            if defender_side.reflect_timer.turns_remaining > 0 and not is_critical_hit:
                if self._battle_state.is_double_battle and defender_partner is not None:
                    damage = 2 * (damage // 3)
                else:
                    damage //= 2

            # Moves hitting both targets do half damage in double battles
            if self._battle_state.is_double_battle and move.target == "BOTH" and defender_partner is not None:
                damage //= 2

            # Moves always do at least 1 damage.
            damage = max(1, damage)

        # '???'-type moves do no damage
        if move_type.name == "???":
            damage = 0

        if move_type.is_special:
            if is_critical_hit and isinstance(attacker, BattlePokemon) and attacker.stats_modifiers.special_attack <= 0:
                damage = special_attack
            elif isinstance(attacker, BattlePokemon):
                damage = _calculate_modified_stat(special_attack, attacker.stats_modifiers.special_attack)
            else:
                damage = special_attack

            damage *= move_power
            damage *= 2 * attacker.level // 5 + 2

            if is_critical_hit and isinstance(defender, BattlePokemon) and defender.stats_modifiers.special_defence > 0:
                damage //= special_defence
            elif isinstance(defender, BattlePokemon):
                damage //= _calculate_modified_stat(special_defence, defender.stats_modifiers.special_defence)
            else:
                damage //= special_defence

            damage //= 50

            # Light Screen
            if defender_side.lightscreen_timer.turns_remaining > 0 and not is_critical_hit:
                if self._battle_state.is_double_battle and defender_partner is not None:
                    damage = 2 * (damage // 3)
                else:
                    damage //= 2

            # Moves hitting both targets do half damage in double battles
            if self._battle_state.is_double_battle and move.target == "BOTH" and defender_partner is not None:
                damage //= 2

            # todo: Check if Cloud Nine or Air Lock
            weather = self._battle_state.weather

            # Rain weakens Fire, boosts Water
            if Weather.Rain is weather:
                if move_type.name == "Fire":
                    damage //= 2
                if move_type.name == "Water":
                    damage = (15 * damage) // 10

            # Any weather except sun weakens solar beam
            if weather in (Weather.Rain, Weather.Sandstorm, Weather.Hail) and move.name == "Solar Beam":
                damage //= 2

            # Sun boosts Fire, weakens Water
            if Weather.Sunny is weather:
                if move_type.name == "Fire":
                    damage = (15 * damage) // 10
                if move_type.name == "Water":
                    damage //= 2

            # todo: Flash Fire

        return damage + 2

    def get_potential_rotation_targets(self, battle_state: BattleState | None = None) -> list[int]:
        """
        Returns the indices of party Pokémon that are usable for battle.
        A Pokémon is considered usable if it has enough HP, is not an egg,
        is not already active, and has a valid move to damage the opponent.
        """
        active_party_indices = self._active_party_indices(battle_state)

        party = get_party()
        usable_pokemon = []

        for index, pokemon in enumerate(party):
            # Skip eggs, fainted Pokémon, or already active Pokémon
            if pokemon.is_egg or not self.pokemon_has_enough_hp(pokemon) or index in active_party_indices:
                continue

            # Check if the Pokémon has any move that can deal damage to the opponent
            if battle_state is not None and battle_state.opponent.active_battler is not None:
                opponent = battle_state.opponent.active_battler

                if self.get_strongest_move_against(pokemon, opponent) is not None:
                    usable_pokemon.append(index)
            else:
                # If there's no opponent context, fall back to checking move usability
                if any(self.move_is_usable(move) for move in pokemon.moves):
                    usable_pokemon.append(index)

        return usable_pokemon

    def select_rotation_target(self, battle_state: BattleState | None = None) -> int | None:
        indices = self.get_potential_rotation_targets(battle_state)
        if len(indices) == 0:
            return None

        active_party_indices = self._active_party_indices(battle_state)

        party = get_party()
        opponent = (
            getattr(getattr(battle_state, "opponent", None), "active_battler", None)
            if battle_state is not None
            else None
        )
        low_level = context.config.battle.switch_strategy == "lowest_level"
        policy = get_switch_policy(SwitchEvaluationContext.FALLBACK)
        if low_level:
            policy = replace(policy, training_priority=4.0, health_ratio=0.5)
        else:
            policy = replace(policy, training_priority=0.0, health_ratio=3.0)

        candidates = []
        for index in indices:
            pokemon = party[index]
            damage_min = damage_max = 1
            opponent_hp = getattr(opponent, "current_hp", 1) if opponent is not None else 1
            if opponent is not None:
                try:
                    move_index = self.get_strongest_move_against(pokemon, opponent)
                    if move_index is not None:
                        damage_range = self.calculate_move_damage_range(
                            pokemon.moves[move_index].move,
                            pokemon,
                            opponent,
                        )
                        damage_min = getattr(damage_range, "min", 1)
                        damage_max = getattr(damage_range, "max", damage_min)
                except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
                    pass
            status = getattr(pokemon, "status_condition", None)
            healthy = status in (None, StatusCondition.Healthy)
            candidates.append(
                SwitchCandidateFacts(
                    party_index=index,
                    hp=getattr(pokemon, "current_hp", 0),
                    max_hp=getattr(pokemon, "total_hp", getattr(pokemon, "current_hp", 0)),
                    opponent_hp=opponent_hp,
                    damage_min=damage_min,
                    damage_max=damage_max,
                    response_facts_known=False,
                    training_priority=max(0.0, 1.0 - (getattr(pokemon, "level", 0) / 100)),
                    healthy=healthy,
                    active_party_indices=frozenset(active_party_indices),
                )
            )

        evaluations = rank_switch_candidates(candidates, policy)
        return evaluations[0].party_index if evaluations else None

    def move_is_usable(self, move: LearnedMove):
        return (
            move is not None
            and move.move.base_power > 0
            and move.pp > 0
            and move.move.name not in context.config.battle.banned_moves
        )

    @staticmethod
    def is_poisoned(pokemon: Pokemon | BattlePokemon) -> bool:
        """Return whether a party/battle Pokémon has a poison status."""

        status = getattr(pokemon, "status_condition", None)
        if status is None:
            status = getattr(pokemon, "status_permanent", None)
        value = getattr(status, "value", status)
        return value in {StatusCondition.Poison.value, StatusCondition.BadPoison.value}

    @staticmethod
    def move_may_inflict_poison(move: "Move") -> bool:
        """Return whether a Gen III move has a poison secondary effect."""

        return getattr(move, "effect", None) in {
            "POISON",
            "TOXIC",
            "POISON_HIT",
            "POISON_FANG",
            "POISON_TAIL",
        }

    # ROM ``sCriticalHitChance``: one critical hit in 16, 8, 4, 3, 2 by critical stage.
    _CRITICAL_ODDS = (16, 8, 4, 3, 2)
    _HIGH_CRITICAL_EFFECTS = frozenset({"HIGH_CRITICAL", "SKY_ATTACK", "BLAZE_KICK", "POISON_TAIL"})

    @staticmethod
    def critical_hit_chance(move: "Move", attacker: "Pokemon | BattlePokemon | None" = None) -> float:
        """Return the modeled Gen III critical-hit chance for a move (``Cmd_critcalc``).

        The stage is 2 with Focus Energy active (a wild Taillow that used it crits one time in four, not one in sixteen: run 115348) plus 1 for
        a high-critical move. Held items (Scope Lens) are not modelled; the attacker's item is rarely known.
        """

        stage = 1 if getattr(move, "effect", None) in BattleStrategyUtil._HIGH_CRITICAL_EFFECTS else 0
        if attacker is not None and TemporaryStatus.FocusEnergy in (getattr(attacker, "status_temporary", None) or ()):
            stage += 2
        return 1 / BattleStrategyUtil._CRITICAL_ODDS[min(stage, len(BattleStrategyUtil._CRITICAL_ODDS) - 1)]

    def pokemon_has_enough_hp(self, pokemon: Pokemon | BattlePokemon):
        return pokemon.current_hp_percentage > context.config.battle.hp_threshold
