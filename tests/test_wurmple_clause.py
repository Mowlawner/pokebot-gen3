"""The Species Clause for Wurmple's two evolution branches, as the owner defined it.

Never two Wurmple. Never two of one branch (a Silcoon and a Beautifly; a Silcoon-branch Wurmple and a Silcoon). One of
each branch is fine (a Cascoon and a Beautifly). A wild Wurmple's own branch comes from its personality, and is read
only when it decides the answer: an owned evolved form settles exactly one branch and no Wurmple is owned.
"""

import pytest

from modules.nuzlocke.rule_config import WurmpleClausePolicy
from modules.nuzlocke.rules import NuzlockeCampaignState, species_clause_conflict_reason

SILCOON_BRANCH = 0 << 16  # (personality >> 16) % 10 <= 4
CASCOON_BRANCH = 5 << 16  # (personality >> 16) % 10 >= 5


def owned(*species, branches=()):
    return NuzlockeCampaignState(captured_species=tuple(species), captured_evolution_branches=tuple(branches))


def blocked(state, species, personality=None, policy=WurmpleClausePolicy.BRANCH):
    return (
        species_clause_conflict_reason(
            state, (species,), personalities=(personality,) if personality is not None else None, wurmple_clause=policy
        )
        is not None
    )


@pytest.mark.parametrize(
    "state, wild, personality, expected_blocked",
    [
        # an owned Wurmple (silcoon branch): never another Wurmple, and its own branch's line is taken
        (owned("Wurmple", branches=[("wurmple", "silcoon")]), "Wurmple", CASCOON_BRANCH, True),
        (owned("Wurmple", branches=[("wurmple", "silcoon")]), "Wurmple", SILCOON_BRANCH, True),
        (owned("Wurmple", branches=[("wurmple", "silcoon")]), "Silcoon", None, True),
        (owned("Wurmple", branches=[("wurmple", "silcoon")]), "Beautifly", None, True),
        (owned("Wurmple", branches=[("wurmple", "silcoon")]), "Cascoon", None, False),
        (owned("Wurmple", branches=[("wurmple", "silcoon")]), "Dustox", None, False),
        # an owned Wurmple (cascoon branch): the mirror
        (owned("Wurmple", branches=[("wurmple", "cascoon")]), "Cascoon", None, True),
        (owned("Wurmple", branches=[("wurmple", "cascoon")]), "Silcoon", None, False),
        # evolved forms only: the same branch is taken, the other is free
        (owned("Silcoon"), "Beautifly", None, True),
        (owned("Silcoon"), "Silcoon", None, True),
        (owned("Silcoon"), "Cascoon", None, False),
        (owned("Cascoon"), "Beautifly", None, False),
        (owned("Beautifly"), "Dustox", None, False),
        # a wild Wurmple's own branch decides, because one branch is settled and no Wurmple is owned
        (owned("Silcoon"), "Wurmple", SILCOON_BRANCH, True),
        (owned("Silcoon"), "Wurmple", CASCOON_BRANCH, False),
        (owned("Cascoon"), "Wurmple", CASCOON_BRANCH, True),
        (owned("Cascoon"), "Wurmple", SILCOON_BRANCH, False),
        (owned("Beautifly"), "Wurmple", CASCOON_BRANCH, False),
        # unknown personality: conservative
        (owned("Silcoon"), "Wurmple", None, True),
        # both branches owned: no Wurmple can fit, whatever its personality
        (owned("Silcoon", "Cascoon"), "Wurmple", SILCOON_BRANCH, True),
        (owned("Silcoon", "Cascoon"), "Wurmple", CASCOON_BRANCH, True),
        # nothing owned in the family
        (owned("Poochyena"), "Wurmple", SILCOON_BRANCH, False),
        (owned(), "Silcoon", None, False),
        # a captured Wurmple with no recorded branch is conservative
        (owned("Wurmple"), "Cascoon", None, True),
    ],
)
def test_branch_policy_table(state, wild, personality, expected_blocked):
    assert blocked(state, wild, personality) is expected_blocked


def test_family_policy_keeps_one_slot_for_the_whole_family():
    state = owned("Silcoon")
    assert blocked(state, "Cascoon", policy=WurmpleClausePolicy.FAMILY) is True
    assert blocked(state, "Wurmple", CASCOON_BRANCH, policy=WurmpleClausePolicy.FAMILY) is True
    assert blocked(state, "Cascoon", policy=WurmpleClausePolicy.BRANCH) is False


def test_other_families_are_unaffected_by_the_wurmple_policy():
    state = owned("Poochyena")
    for policy in WurmpleClausePolicy:
        assert blocked(state, "Mightyena", policy=policy) is True
        assert blocked(state, "Zigzagoon", policy=policy) is False


def test_the_policy_defaults_to_branch_and_is_validated():
    from modules.nuzlocke.rule_config import CampaignRulesConfig

    assert CampaignRulesConfig().wurmple_clause is WurmpleClausePolicy.BRANCH
    assert (
        CampaignRulesConfig.from_names(["species_clause"], wurmple_clause="family").wurmple_clause
        is WurmpleClausePolicy.FAMILY
    )
    with pytest.raises(ValueError):
        CampaignRulesConfig.from_names(["species_clause"], wurmple_clause="nonsense")


def test_the_runtime_reads_a_wild_wurmples_personality_from_the_battle():
    """End to end through the runtime: an owned Silcoon allows a Cascoon-branch wild Wurmple but not a Silcoon-branch one."""

    from dataclasses import replace

    from modules.nuzlocke.rule_config import CampaignRulesConfig
    from modules.nuzlocke.rules import LocationEncounter, PENDING
    from modules.nuzlocke.runtime import NuzlockeRuntime
    from tests.test_nuzlocke_runtime import InventorySnapshot, ItemQuantity, snapshot

    area = (1, 2)
    runtime = NuzlockeRuntime(rule_config=CampaignRulesConfig.from_names(["one_encounter_per_area", "species_clause"]))
    balls = InventorySnapshot((), (ItemQuantity("Poké Ball", 3),), ())
    runtime.update(replace(snapshot(1, pokedex_received=True), inventory=balls))
    runtime.rules_projection._state = NuzlockeCampaignState(
        encounters=(LocationEncounter(area, PENDING, eligible=True),), captured_species=("Silcoon",)
    )
    cascoon_branch = runtime.capture_eligibility_for(
        area, is_wild=True, is_trainer=False, species=("Wurmple",), personalities=(CASCOON_BRANCH,)
    )
    silcoon_branch = runtime.capture_eligibility_for(
        area, is_wild=True, is_trainer=False, species=("Wurmple",), personalities=(SILCOON_BRANCH,)
    )
    unknown = runtime.capture_eligibility_for(area, is_wild=True, is_trainer=False, species=("Wurmple",))
    assert cascoon_branch.eligible and not cascoon_branch.duplicate
    assert not silcoon_branch.eligible and silcoon_branch.duplicate
    assert not unknown.eligible and unknown.duplicate
