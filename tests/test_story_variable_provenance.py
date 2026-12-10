"""The campaign facts read the same Littleroot and Birch variables at the same thresholds in Ruby as in Emerald, checked against both games' pret scripts.

AGENTS.md: a numeric guard is never inferred from an observed value; it is recorded with its source assignment. The facts in ``campaign_state.derive_campaign_facts``
use ``LITTLEROOT_INTRO_STATE >= 3`` (setup), ``LITTLEROOT_RIVAL_STATE >= 3`` (rival met), ``BIRCH_LAB_STATE`` 3 (starter), 4 (Route 103 rival) and 5 (Pokédex), and
the flag ``RESCUED_BIRCH`` (set when the bag is touched). This test reads those assignments out of the two source trees (skipped when a tree is absent, for example
when macOS has purged ``/tmp``) so the claim stays checkable.
"""

import re
from pathlib import Path

import pytest
from modules.local_settings import pret_source_tree

EMERALD = pret_source_tree("emerald") / "data"
RUBY = pret_source_tree("ruby") / "data"


def assignments(root: Path, variable: str) -> dict[int, list[str]]:
    """``{value: [file:label]}`` of every ``setvar VARIABLE, value`` in a pret data tree."""

    found: dict[int, list[str]] = {}
    for path in sorted(root.rglob("*.inc")):
        label = None
        for line in path.read_text(errors="replace").splitlines():
            head = re.match(r"^(\w+)::?", line)
            if head:
                label = head.group(1)
            match = re.match(rf"\s*setvar {variable}, (\d+)", line)
            if match:
                found.setdefault(int(match.group(1)), []).append(f"{path.parent.name}/{path.name}:{label}")
    return found


@pytest.fixture(scope="module")
def trees():
    if not EMERALD.is_dir() or not RUBY.is_dir():
        pytest.skip("the pokeemerald and pokeruby source trees are not on this machine")


@pytest.mark.parametrize(
    "variable, values",
    [
        ("VAR_LITTLEROOT_INTRO_STATE", {3}),
        ("VAR_LITTLEROOT_RIVAL_STATE", {3}),
        ("VAR_BIRCH_LAB_STATE", {2, 3, 4, 5}),
    ],
)
def test_both_games_assign_the_values_the_facts_test_for(trees, variable, values):
    assert values <= set(assignments(EMERALD, variable)), f"Emerald does not assign {variable} to {values}"
    assert values <= set(assignments(RUBY, variable)), f"Ruby does not assign {variable} to {values}"


def test_the_bag_script_sets_the_rescue_flag_before_the_starter_is_chosen_in_both_games(trees):
    for root, label in ((EMERALD, "Route101_EventScript_BirchsBag"), (RUBY, "Route101_EventScript_14EA7F")):
        body = (root / "maps" / "Route101" / "scripts.inc").read_text()
        script = body[body.index(label + "::") :].split("\n\n")[0]
        assert script.index("setflag FLAG_RESCUED_BIRCH") < script.index("ChooseStarter")
