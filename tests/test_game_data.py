"""The seam between the campaign layer and a game's data: Emerald by default, nothing else's data for any other game."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.game_profile import EMERALD, UnsupportedGameError
from modules.nuzlocke import game_data


def _with_rom(rom):
    return patch("modules.context.context", SimpleNamespace(rom=rom))


def test_with_no_rom_loaded_the_emerald_data_is_the_default():
    with _with_rom(None):
        assert game_data.active_profile() is EMERALD
        assert game_data.bosses()[0].objective_id == "defeat_roxanne"


def test_an_emerald_rom_gets_the_emerald_boss_table_and_registry():
    from modules.nuzlocke.emerald_campaign_registry import emerald_bosses, emerald_capability_definition

    with _with_rom(SimpleNamespace(game_code="BPE")):
        assert game_data.bosses() == emerald_bosses()
        assert game_data.capability_definition("defeat_roxanne") == emerald_capability_definition("defeat_roxanne")
        assert game_data.healing_sources()


@pytest.mark.parametrize("code", ["ZZZ", "XXX"])
def test_a_rom_with_no_profile_raises_instead_of_receiving_emerald_data(code):
    with _with_rom(SimpleNamespace(game_code=code)):
        for call in (
            game_data.bosses,
            game_data.healing_sources,
            game_data.pokeball_sources,
            game_data.map_access_requirements,
        ):
            with pytest.raises(UnsupportedGameError):
                call()
        with pytest.raises(UnsupportedGameError):
            game_data.capability_definition("defeat_roxanne")


def test_the_generic_campaign_modules_no_longer_import_the_emerald_catalogs_directly():
    """Only ``game_data`` (and the package's public exports) may import the Emerald registry, catalogs and scene executors.

    ``EmeraldBossDefinition`` is a data type used in annotations, so importing just that name is allowed.
    """

    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "modules"
    pattern = re.compile(
        r"^\s*from\s+[.\w]*emerald_(?:campaign_registry|healing_catalog|pokeball_catalog|capabilities)\s+import\s+(.+)$",
        re.MULTILINE,
    )
    offenders = []
    for path in sorted(root.rglob("*.py")):
        if path.name.startswith("emerald_") or path.name in {"game_data.py", "__init__.py"}:
            continue
        for match in pattern.finditer(path.read_text()):
            if match.group(1).strip() != "EmeraldBossDefinition":
                offenders.append(f"{path.relative_to(root)}: {match.group(0).strip()}")
    assert offenders == []


def test_each_games_screen_readers_come_from_its_own_profile():
    from modules.game_profile import FIRERED, RUBY, SAPPHIRE
    from modules.nuzlocke import ruby_opening_observation as ruby
    from modules.nuzlocke.emerald_menu_observation import observe_emerald_menu

    emerald = game_data.observers(EMERALD)
    assert emerald.menu is observe_emerald_menu
    ruby_readers = game_data.observers(RUBY)
    assert ruby_readers.menu is ruby.observe_ruby_menu and ruby_readers.gender_task is ruby.ruby_active_gender_task
    assert ruby_readers.confirmation is ruby.observe_ruby_confirmation
    assert game_data.observers(SAPPHIRE).menu is ruby.observe_ruby_menu  # Sapphire's opening screens are Ruby's
    assert (
        game_data.observers(FIRERED).menu() is None
    )  # FireRed's scene executors read their own screens; the shared reader reports none


def test_the_stories_first_scenes_differ_where_the_games_scripts_do():
    from modules.game_profile import RUBY

    emerald = game_data.story_rules(EMERALD)
    assert (
        emerald.post_clock_script_suffix == "_EventScript_GoSeeRoom"
        and emerald.rival_meeting_script_suffix == "_EventScript_RivalsPokeBall"
    )
    ruby = game_data.story_rules(RUBY)
    assert (
        ruby.post_clock_script_suffix is None and ruby.rival_meeting_script_suffix == "RivalsHouse_2F_EventScript_Rival"
    )
    with pytest.raises(UnsupportedGameError):
        game_data.story_rules(game_data.GameProfile("x", "X", "rse", frozenset({"XXX"}), "r", None, False))


def test_rubys_roxanne_has_her_own_minimum_level_and_the_same_cap():
    from modules.game_profile import RUBY

    with patch.object(game_data, "active_profile", lambda: RUBY):
        ruby = game_data.bosses()[0]
    with patch.object(game_data, "active_profile", lambda: EMERALD):
        emerald = game_data.bosses()[0]
    assert (emerald.minimum_level, emerald.level_cap, emerald.preparation_level) == (12, 15, 15)
    assert (ruby.minimum_level, ruby.level_cap, ruby.preparation_level) == (14, 15, 15)


def test_the_second_badge_bosses_follow_each_games_own_party():
    """Brawly: Emerald Machop 16, Meditite 16, Makuhita 19; Ruby and Sapphire Machop 17, Makuhita 18 (no Meditite). Misty: Staryu 18, Starmie 21."""

    from modules.game_profile import FIRERED, LEAFGREEN, RUBY, SAPPHIRE

    def second(profile):
        with patch.object(game_data, "active_profile", lambda: profile):
            boss = game_data.bosses()[1]
        return boss.objective_id, boss.level_cap, boss.preparation_level, boss.minimum_level, boss.completion_fact

    assert second(EMERALD) == ("defeat_brawly", 19, 19, 16, "second_badge_obtained")
    assert second(RUBY) == ("defeat_brawly", 18, 18, 15, "second_badge_obtained")
    assert second(SAPPHIRE) == ("defeat_brawly", 18, 18, 15, "second_badge_obtained")
    assert second(FIRERED) == ("defeat_misty", 21, 21, 18, "second_badge_obtained")
    assert second(LEAFGREEN) == ("defeat_misty", 21, 21, 18, "second_badge_obtained")


def test_the_active_boss_follows_the_games_own_table():
    from modules.game_profile import RUBY
    from modules.nuzlocke.campaign_state import CampaignFacts, Fact

    facts = CampaignFacts(**{name: Fact.known(False) for name in CampaignFacts.__dataclass_fields__})
    with patch.object(game_data, "active_profile", lambda: RUBY):
        progression = game_data.active_boss(facts)
    assert progression.active_boss.objective_id == "defeat_roxanne" and progression.active_boss.minimum_level == 14


def test_ruby_applies_the_story_gates_while_it_is_experimental(monkeypatch):
    """On Ruby the requirements were silently empty (``campaign_profile_for(rom) is not EMERALD``), so Route 104 counted as open with Wally's scene unfinished."""

    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.game_profile import RUBY
    from modules.nuzlocke import campaign_reachability, game_data

    ruby = SimpleNamespace(game_code="AXV", is_rse=True, is_rs=True, is_emerald=False)
    monkeypatch.setattr(game_data, "active_profile", lambda: RUBY)
    with patch("modules.context.context", SimpleNamespace(rom=ruby)):
        ids = {requirement.requirement_id for requirement in campaign_reachability._default_access_requirements()}
    assert "route104:petalburg_wally" in ids


def test_the_emerald_catalog_gate_follows_the_profile_not_the_game_name(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.modes import campaign as campaign_mode

    ruby = SimpleNamespace(game_code="AXV", is_rse=True, is_rs=True, is_emerald=False)
    unknown = SimpleNamespace(game_code="ZZZ", is_rse=True, is_rs=True, is_emerald=False)
    monkeypatch.delenv("POKEBOT_EXPERIMENTAL_GAME_PROFILES", raising=False)
    with patch.object(campaign_mode, "context", SimpleNamespace(rom=unknown)):
        assert (
            campaign_mode._emerald_campaign_data_applies() is False
        )  # RSE-shaped but no profile: the profile decides, not the game name
    with patch.object(campaign_mode, "context", SimpleNamespace(rom=ruby)):
        assert campaign_mode._emerald_campaign_data_applies() is True  # Ruby has a supported profile of its own
