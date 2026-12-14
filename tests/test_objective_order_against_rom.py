"""The declared objective order must agree with the ROM's own guards (run 24: the theft scene was ordered before Roxanne).

Two layers. The first needs no ROM and checks the declared graph itself: no cycle, and the controller's copy of the fact chain
(``_CAMPAIGN_FACT_PREREQUISITES``) agrees with the objectives. The second reads the pret source: for every objective whose
completion is a ROM flag, the script that sets the flag has a guard (``var == value``), the scripts that set that variable to that
value set flags of their own, and the objectives those flags complete must be prerequisites of the guarded objective. Nothing in the
second layer names an objective pair: the pairs come out of the scripts.

The source tree defaults to the pokeemerald path from ``modules/local_settings.py``; set ``POKEEMERALD_SOURCE`` to use another checkout (revision-specific:
these are the BPEE guards the campaign targets). The ROM layer is skipped when no tree is available.
"""

import os
import re
from pathlib import Path

import pytest

from modules.nuzlocke.campaign_controller import _CAMPAIGN_FACT_PREREQUISITES
from modules.nuzlocke.campaign_objectives import campaign_objective_producers, initial_emerald_campaign
from modules.local_settings import pret_source_tree

SOURCE = Path(str(pret_source_tree("emerald")))
FACT_PREFIX = "campaign_fact:"


def declared_edges():
    """``{objective_id: {prerequisite objective ids}}`` from the declared prerequisites and the producers index."""

    objectives = initial_emerald_campaign()
    producers = campaign_objective_producers(objectives)
    edges = {}
    for objective in objectives:
        required = set()
        for prerequisite in objective.prerequisites:
            for producer in producers.get(prerequisite.predicate_id, ()):
                if producer.objective_id != objective.objective_id:
                    required.add(producer.objective_id)
        edges[objective.objective_id] = required
    return edges


def ancestors(edges, objective_id):
    seen, stack = set(), list(edges.get(objective_id, ()))
    while stack:
        current = stack.pop()
        if current not in seen:
            seen.add(current)
            stack.extend(edges.get(current, ()))
    return seen


def test_the_declared_objectives_have_no_cycle():
    """A cycle is a deadlock: nothing in it can ever start. (Before the fix: stolen -> recovered -> Roxanne -> stolen.)"""

    edges = declared_edges()
    cyclic = sorted(objective for objective in edges if objective in ancestors(edges, objective))
    assert cyclic == [], f"objectives that are their own prerequisite: {cyclic}"


def _controller_closure(fact):
    closure, stack = set(), list(_CAMPAIGN_FACT_PREREQUISITES.get(fact, ()))
    while stack:
        current = stack.pop()
        if current not in closure:
            closure.add(current)
            stack.extend(_CAMPAIGN_FACT_PREREQUISITES.get(current, ()))
    return closure


def _fact_of(objective_id):
    objective = next(o for o in initial_emerald_campaign() if o.objective_id == objective_id)
    predicate = objective.completion.predicate_id
    return predicate.removeprefix(FACT_PREFIX) if predicate.startswith(FACT_PREFIX) else None


def test_the_controller_chain_never_contradicts_the_objective_order():
    """The controller keeps a second copy of the fact chain. It may omit edges, but it must not invert one the objectives declare."""

    edges = declared_edges()
    inverted = []
    for objective_id, needed in edges.items():
        fact = _fact_of(objective_id)
        for needed_id in needed:
            needed_fact = _fact_of(needed_id)
            if (
                fact
                and needed_fact
                and needed_fact in _CAMPAIGN_FACT_PREREQUISITES
                and fact in _controller_closure(needed_fact)
            ):
                inverted.append(f"objectives: {objective_id} needs {needed_id}; controller: {needed_fact} needs {fact}")
    assert inverted == []


# -- the ROM layer ---------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def rom_model():
    if not (SOURCE / "data" / "maps").is_dir():
        pytest.skip(f"no pokeemerald source tree at {SOURCE}")
    from modules.nuzlocke.requirement_graph import load

    return load(SOURCE)


def _reducer_inputs():
    """Names of the flags and variables the pure campaign-fact reducer reads (parsed from its source, no fact names involved)."""

    text = (Path(__file__).resolve().parents[1] / "modules" / "nuzlocke" / "campaign_state.py").read_text()
    flags = set(re.findall(r"_flag\(\s*(?:observation\.flags|snapshot\.progression\.badges),\s*\"(\w+)\"", text))
    variables = set(re.findall(r"_var\(\s*observation\.variables,\s*\"(\w+)\"", text))
    return flags, variables


def _facts_true(flags_on=(), variables=None):
    """Campaign facts that are true when only the given flags are set and the given variables hold, else everything is 0/False."""

    from dataclasses import fields

    from modules.memory import GameState as State
    from modules.nuzlocke.campaign_state import CampaignFacts, Fact, derive_campaign_facts
    from modules.nuzlocke.snapshots import (
        CampaignObservationLifecycle,
        CampaignObservationSnapshot,
        InventorySnapshot,
        NamedFlag,
        NamedVariable,
        NuzlockeSnapshot,
        PlayerSnapshot,
        ProgressionSnapshot,
        StorageSnapshot,
    )

    flag_names, variable_names = _reducer_inputs()
    values = dict(variables or {})
    snapshot = NuzlockeSnapshot(
        0,
        "test",
        State.TITLE_SCREEN,
        PlayerSnapshot(None, None, None, None, None, None, False),
        (),
        InventorySnapshot((), (), ()),
        None,
        StorageSnapshot(0, ()),
        ProgressionSnapshot(tuple(NamedFlag(name, name in flags_on) for name in sorted(flag_names))),
        game_state_available=True,
        player_available=False,
        party_available=False,
        inventory_available=False,
        pc_available=False,
        battle_available=False,
        campaign_observation=CampaignObservationSnapshot(
            flags=tuple(NamedFlag(name, name in flags_on) for name in sorted(flag_names)),
            variables=tuple(NamedVariable(name, values.get(name, 0)) for name in sorted(variable_names | set(values))),
            text_speed=2,
            available=True,
            lifecycle=CampaignObservationLifecycle.ACTIVE,
        ),
    )
    facts = derive_campaign_facts(snapshot, Fact.unavailable(), Fact.unavailable())
    return {
        field.name
        for field in fields(CampaignFacts)
        if isinstance(getattr(facts, field.name), Fact) and getattr(facts, field.name).value is True
    }


_FACTS_CACHE = {}


def _flag_only_facts(flag):
    """Facts that become true when ``flag`` alone is set (cached: the reducer is pure)."""

    if flag not in _FACTS_CACHE:
        _FACTS_CACHE[flag] = _facts_true(flags_on={flag}) - _facts_true()
    return _FACTS_CACHE[flag]


def objectives_completed_by(command, name, value):
    """Objectives whose completion fact becomes true when the script effect sets the flag ``name`` (flags only).

    Variable effects are deliberately not mapped: a fact derived from ``var >= n`` also flips for every later script that sets the
    variable higher, so the objective's own scene cannot be told from them and the check would blame the wrong scripts. Objectives
    whose fact is a variable threshold (Wally, the Woods, Mr. Stone) are therefore not covered by this derivation.
    """

    if command != "setflag":
        return []
    newly = _flag_only_facts(name.removeprefix("FLAG_"))
    return [
        objective.objective_id
        for objective in initial_emerald_campaign()
        if objective.completion.predicate_id.removeprefix(FACT_PREFIX) in newly
    ]


def rom_required_objectives(model):
    """``{objective: {(objective needed, ROM reason)}}`` derived from the scripts and the real fact reducer."""

    from modules.nuzlocke.requirement_graph import producers_of

    required = {}
    for objective in initial_emerald_campaign():
        # What does this objective's completion look like in the ROM? Every flag/variable effect that flips its fact.
        signals = []
        for entry in model.entries:
            for command, name, value in entry.effects.sets:
                if objective.objective_id in objectives_completed_by(command, name, value):
                    signals.append(entry)
                    break
        for entry in signals:
            if entry.guard is None:
                continue
            variable, value = entry.guard
            for producer in producers_of(model, variable):
                if not any(name == variable and setvalue == value for command, name, setvalue in producer.effects.sets):
                    continue
                for command, name, setvalue in producer.effects.sets:
                    for needed in objectives_completed_by(command, name, setvalue):
                        if needed != objective.objective_id:
                            required.setdefault(objective.objective_id, set()).add(
                                (needed, f"{entry.name} needs {variable}=={value}, set by {producer.name}")
                            )
    return required


def test_the_rom_guards_agree_with_the_declared_prerequisites(rom_model):
    edges = declared_edges()
    missing = [
        f"{objective} must come after {needed} ({why})"
        for objective, needs in sorted(rom_required_objectives(rom_model).items())
        for needed, why in sorted(needs)
        if needed not in ancestors(edges, objective)
    ]
    assert missing == []


def test_the_rom_layer_actually_finds_the_theft_scene_guard(rom_model):
    """Guard against a vacuous pass: the derivation must produce the Roxanne -> theft edge that run 24 exposed."""

    required = rom_required_objectives(rom_model)
    assert "defeat_roxanne" in {needed for needed, _ in required.get("complete_rustboro_goods_stolen", ())}


def test_roxanne_has_no_rom_guard_on_the_devon_chain(rom_model):
    """The gym script tests nothing: no derived prerequisite on Roxanne, and none of the Devon objectives is declared before her."""

    assert "defeat_roxanne" not in rom_required_objectives(rom_model)
    declared = ancestors(declared_edges(), "defeat_roxanne") | ancestors(declared_edges(), "prepare_roxanne")
    devon = {
        "complete_rustboro_goods_stolen",
        "report_devon_goods",
        "recover_devon_goods",
        "return_devon_goods",
        "meet_mr_stone",
    }
    assert declared & devon == set()


def test_the_controller_chain_carries_the_rom_derived_prerequisites(rom_model):
    """Where both facts are in the controller's chain, the ROM-derived prerequisite must be in it too (it used to say visited_rustboro)."""

    missing = []
    for objective_id, needs in rom_required_objectives(rom_model).items():
        fact = _fact_of(objective_id)
        if fact not in _CAMPAIGN_FACT_PREREQUISITES:
            continue
        for needed_id, why in needs:
            needed_fact = _fact_of(needed_id)
            if needed_fact in _CAMPAIGN_FACT_PREREQUISITES and needed_fact not in _controller_closure(fact):
                missing.append(f"{fact} needs {needed_fact} ({why})")
    assert missing == []


def test_roxanne_level_band_is_her_party_in_the_rom(rom_model):
    """Floor = her lowest level, cap and preparation target = her highest (owner, 2026-11-20); the numbers come from the source."""

    from modules.nuzlocke.emerald_campaign_registry import EMERALD_BOSSES

    text = (SOURCE / "src" / "data" / "trainer_parties.h").read_text()
    block = re.search(r"sParty_Roxanne1\[\]\s*=\s*\{(.*?)\n\};", text, re.S)
    assert block, "sParty_Roxanne1 not found in the source tree"
    levels = [int(level) for level in re.findall(r"\.lvl\s*=\s*(\d+)", block.group(1))]
    assert levels, "no levels parsed"
    roxanne = next(boss for boss in EMERALD_BOSSES if boss.objective_id == "defeat_roxanne")
    assert (roxanne.minimum_level, roxanne.level_cap, roxanne.preparation_level) == (
        min(levels),
        max(levels),
        max(levels),
    )
