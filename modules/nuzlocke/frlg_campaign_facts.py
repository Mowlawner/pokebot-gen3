"""FireRed and LeafGreen campaign facts from the save-backed flags and variables (pret/pokefirered ``ce6406d8``).

The counterpart of the Emerald branch of ``campaign_state.derive_campaign_facts``, kept in its own module so the two do not grow into each other. Every boundary below was
read off the scripts that set it:

* ``starter_obtained``: ``FLAG_SYS_POKEMON_GET`` is set *before* the starter's nickname prompt (``..._EventScript_ChoseStarter``), so, as in Emerald, it is not completion: the
  lab variable ``MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB`` reaches 3 only after the rival has taken his starter (``..._RivalTakesStarter``).
* ``intro_rival_battle_complete``: that variable is 4 and ``FLAG_BEAT_RIVAL_IN_OAKS_LAB`` set by ``..._EndRivalBattle``.
* ``oak_parcel_obtained``: the Viridian Mart scene (``ViridianCity_Mart_EventScript_ParcelScene``) sets the lab variable to 5 and ``MAP_SCENE_VIRIDIAN_CITY_MART`` to 1.
* ``pokedex_received``: ``FLAG_SYS_POKEDEX_GET``, set by ``..._EventScript_ReceiveDexScene`` together with the five Poké Balls. The lab variable is 6 once the whole scene has run.
* ``viridian_old_man_tutorial_complete``: ``MAP_SCENE_VIRIDIAN_CITY_OLD_MAN`` is 2 (the Pokédex scene sets it to 1; the tutorial battle's script sets it to 2).
* ``first_badge_obtained``: ``FLAG_BADGE01_GET``; ``second_badge_obtained``: ``FLAG_BADGE02_GET`` (Misty's script, ``CeruleanCity_Gym_EventScript_DefeatedMisty``).

Facts that only exist in the Ruby, Sapphire and Emerald story stay unavailable. There is no real-time clock in these games, so ``wall_clock_set`` is true once the game runs
(nothing to do). Text speed is written to FAST from the overworld (``battle_scene_option.apply_text_speed_preference``), so ``text_speed_fast`` turns true by itself.
"""

from __future__ import annotations

from .campaign_state import CampaignFacts, Fact, FactStatus, _flag, _var
from .rule_config import PokeballRestockPolicy


def _at_least(variable: Fact, value: int) -> Fact:
    return Fact.known(variable.value >= value) if variable.is_known else Fact(None, variable.status)


def derive_frlg_campaign_facts(
    snapshot,
    inventory: Fact,
    *,
    pokeball_policy: PokeballRestockPolicy | None = None,
    require_set_battle_style: bool = False,
) -> CampaignFacts:
    observation = snapshot.campaign_observation
    pokeball_policy = pokeball_policy or PokeballRestockPolicy()
    available = observation.available

    lab = _var(observation.variables, "MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB", available)
    mart = _var(observation.variables, "MAP_SCENE_VIRIDIAN_CITY_MART", available)
    old_man = _var(observation.variables, "MAP_SCENE_VIRIDIAN_CITY_OLD_MAN", available)
    pokemon_get = _flag(observation.flags, "SYS_POKEMON_GET", available)
    pokedex_flag = _flag(observation.flags, "SYS_POKEDEX_GET", available)
    beat_rival = _flag(observation.flags, "BEAT_RIVAL_IN_OAKS_LAB", available)

    raw_text_speed = (
        Fact.unavailable()
        if not available
        else Fact.known(observation.text_speed == 2) if observation.text_speed is not None else Fact.unknown()
    )
    battle_style_set = (
        Fact.unavailable()
        if not available
        else Fact.known(observation.battle_style_set) if observation.battle_style_set is not None else Fact.unknown()
    )
    # The game runs once the new-game speech is over (the observation is available only then), and there is no clock to set.
    setup = Fact.known(True) if available else Fact.unavailable()
    wall_clock = setup

    if lab.is_known and pokemon_get.is_known:
        starter = Fact.known(lab.value >= 3 and pokemon_get.value)
    else:
        starter = Fact(None, lab.status if lab.status is not FactStatus.KNOWN else pokemon_get.status)

    if beat_rival.is_known and beat_rival.value:
        rival_battle = Fact.known(True)
    elif lab.is_known:
        rival_battle = Fact.known(lab.value >= 4)
    else:
        rival_battle = Fact(None, lab.status)

    parcel = _at_least(lab, 5)
    pokedex = pokedex_flag
    received_balls = _at_least(lab, 6)
    tutorial = _at_least(old_man, 2)
    first_badge = _flag(observation.flags, "BADGE01_GET", available)
    second_badge = _flag(observation.flags, "BADGE02_GET", available)

    ball_count = (
        sum(item.quantity for item in inventory.value.poke_balls if item.name.casefold() != "master ball")
        if inventory.is_known
        else None
    )
    balls = Fact.known(ball_count > 0) if inventory.is_known else Fact(None, inventory.status)
    sufficient = (
        Fact.known(not pokeball_policy.needs_restock(ball_count))
        if inventory.is_known
        else Fact(None, inventory.status)
    )

    text_speed = raw_text_speed
    if require_set_battle_style:
        # As in the Emerald branch: when the optional Set rule is on, the startup settings boundary needs both settings.
        text_speed = (
            Fact.known(True)
            if raw_text_speed.is_known and raw_text_speed.value and battle_style_set.is_known and battle_style_set.value
            else (
                Fact.known(False)
                if raw_text_speed.is_known and battle_style_set.is_known
                else Fact(None, raw_text_speed.status if not raw_text_speed.is_known else battle_style_set.status)
            )
        )

    return CampaignFacts(
        text_speed,
        setup,
        wall_clock,
        Fact.unavailable(),  # rival_met: a Hoenn scene
        Fact.unavailable(),  # birch_rescued
        starter,
        rival_battle,
        pokedex,
        balls,
        received_balls,
        pokedex,  # nuzlocke_started: the Pokédex receipt is the boundary, as everywhere
        Fact.unavailable(),  # visited_petalburg
        Fact.unavailable(),  # devon_goods_recovered
        Fact.unavailable(),  # visited_rustboro
        first_badge,
        second_badge_obtained=second_badge,
        pokeballs_received=received_balls,
        pokeballs_sufficient=sufficient,
        battle_style_set=battle_style_set,
        oak_parcel_obtained=parcel,
        viridian_old_man_tutorial_complete=tutorial,
        oak_lab_state=lab,
        viridian_mart_state=mart,
        viridian_old_man_state=old_man,
    )
