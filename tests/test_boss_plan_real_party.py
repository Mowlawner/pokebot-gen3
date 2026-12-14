"""The boss plan for Brock built from a real captured party (supervised run 201408: Bulbasaur start, Mankey/Bulbasaur/... trainees).

The synthetic tests in ``test_boss_plan.py`` hand the plan invented win rates. This one loads the state the bot captured when it planned the
fight, reads the real party from the emulator, resolves Brock's real roster from the ROM, runs the real readiness search, and builds the plan, so the
Onix answer is the search's, not the test's. Emulator tier.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.emulator

STATE = Path(__file__).parent / "states" / "firered" / "at_boss_plan_defeat_brock_bulbasaur_party.ss1"


@pytest.fixture(scope="module")
def brock_plan():
    try:
        from tests.utility import _load_test_state

        _load_test_state(STATE)
        from modules.nuzlocke.resource_runtime import _boss_checkpoint
        from modules.pokemon_party import get_party
        from modules.trainer_readiness import assess_trainer_checkpoint, live_party_readiness_members
    except Exception as error:  # no ROM on this machine
        pytest.skip(f"emulator state unavailable: {error}")
    checkpoint = _boss_checkpoint("defeat_brock")
    assert checkpoint is not None and checkpoint.party, "Brock's checkpoint did not resolve from the ROM"
    party = get_party()
    members = {index: (pokemon.species.name, int(pokemon.level)) for index, pokemon in enumerate(party)}
    readiness = assess_trainer_checkpoint(checkpoint, live_party_readiness_members(party))
    from modules.nuzlocke.boss_plan import build_boss_plan

    plan = build_boss_plan("defeat_brock", readiness, checkpoint.party, members)
    return plan, checkpoint, members


def test_brocks_roster_is_geodude_then_onix(brock_plan):
    _, checkpoint, _ = brock_plan
    assert [(member.species, int(member.level)) for member in checkpoint.party] == [("Geodude", 12), ("Onix", 14)]


def test_the_real_party_has_a_finished_answer_for_onix_and_a_distinct_fallback(brock_plan):
    plan, _, members = brock_plan
    assert plan is not None
    geodude, onix = plan.answers
    assert onix.primary is not None, f"no finished answer for Onix: {plan.describe()}"
    assert onix.primary_name and members[onix.primary][1] >= 12
    assert onix.fallback is None or onix.fallback != onix.primary
    assert "Onix L14:" in plan.describe() and "Geodude L12:" in plan.describe()
