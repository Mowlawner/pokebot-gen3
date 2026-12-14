"""A trainer stops being a gate the moment it is beaten (owner, 2026-11-27; the 2026-11-23 audit: the planning layer kept reporting beaten trainers as gates).

The static hazard geometry is cached per map; WHO IS DEFEATED is read from the ROM's trainer flags on every query.
"""

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import patch

from modules import map_connectivity

MAP = (0, 19)


@dataclass(frozen=True)
class FakeTrainer:
    trainer_id: str
    local_id: int
    trainer_defeated: bool | None = None


def reachability(flags):
    """A reachability object whose map has two trainers; ``flags`` maps local id -> defeated (mutable: the test flips it)."""

    instance = object.__new__(map_connectivity.StaticPortReachability)
    trainers = (FakeTrainer("trainer:(0, 19):1", 1), FakeTrainer("trainer:(0, 19):2", 2))
    templates = tuple(
        type(
            "Template",
            (),
            {
                "local_id": trainer.local_id,
                "is_trainer_defeated": property(lambda self, lid=trainer.local_id: flags[lid]),
            },
        )()
        for trainer in trainers
    )

    def hazard_locations(trainer, tiles, all_trainers):
        # a defeated trainer has no sight line (as the real function); the geometry is requested as undefeated, so it must be present here
        assert trainer.trainer_defeated is False
        return frozenset({(MAP, (trainer.local_id, trainer.local_id))})

    patches = (
        patch("modules.map.get_map_metadata", return_value=SimpleNamespace(objects=templates)),
        patch("modules.overworld._static_map_observations", {MAP: SimpleNamespace(tiles={})}),
        patch("modules.overworld.prewarm_static_map_observation"),
        patch("modules.overworld.static_trainer_observations", return_value=trainers),
        patch("modules.overworld.trainer_hazard_locations", side_effect=hazard_locations),
    )
    return instance, patches


def hazards_with(flags_sequence):
    flags = {1: False, 2: False}
    instance, patches = reachability(flags)
    results = []
    for context in patches:
        context.start()
    try:
        for change in flags_sequence:
            flags.update(change)
            results.append(sorted(instance._trainer_hazards(MAP)))
    finally:
        for context in patches:
            context.stop()
    return results


def test_a_trainer_drops_out_of_the_hazards_as_soon_as_its_flag_is_set_without_a_cache_reset():
    first, second, third = hazards_with([{}, {1: True}, {2: True}])
    assert first == ["trainer:(0, 19):1", "trainer:(0, 19):2"]
    assert second == ["trainer:(0, 19):2"]
    assert third == []  # the second flag is set as well (the flags persist across the sequence)


def test_a_flag_cleared_again_brings_the_hazard_back():
    results = hazards_with([{1: True}, {1: False}])
    assert results == [["trainer:(0, 19):2"], ["trainer:(0, 19):1", "trainer:(0, 19):2"]]


def test_an_unreadable_flag_keeps_the_trainer_a_hazard():
    flags = {1: False, 2: False}
    instance, patches = reachability(flags)
    for context in patches:
        context.start()
    try:
        instance._trainer_hazards(MAP)  # builds the geometry cache
        template_flags = instance.__dict__["_hazard_cache"][MAP]
        broken = {}
        for trainer_id, (tiles, template) in template_flags.items():
            template_type = type(
                "Broken",
                (),
                {
                    "local_id": template.local_id,
                    "is_trainer_defeated": property(lambda self: (_ for _ in ()).throw(RuntimeError("x"))),
                },
            )
            broken[trainer_id] = (tiles, template_type())
        instance.__dict__["_hazard_cache"][MAP] = broken
        assert sorted(instance._trainer_hazards(MAP)) == ["trainer:(0, 19):1", "trainer:(0, 19):2"]
    finally:
        for context in patches:
            context.stop()


def test_cached_gates_are_not_reused_across_a_change_in_who_is_defeated():
    flags = {1: False, 2: False}
    instance, patches = reachability(flags)
    calls = []
    instance._derive_gate_trainers = lambda map_id, arrivals, edge, capabilities: calls.append(
        tuple(sorted(instance._trainer_hazards(map_id)))
    ) or tuple(calls[-1])
    for context in patches:
        context.start()
    try:
        edge, arrivals = object(), ((1, 1),)
        first = instance.gate_trainers(MAP, arrivals, edge)
        again = instance.gate_trainers(MAP, arrivals, edge)
        flags[1] = True
        after = instance.gate_trainers(MAP, arrivals, edge)
    finally:
        for context in patches:
            context.stop()
    assert first == again == ("trainer:(0, 19):1", "trainer:(0, 19):2")  # cached while nothing changed (one derivation)
    assert after == ("trainer:(0, 19):2",) and len(calls) == 2  # re-derived once the state changed
