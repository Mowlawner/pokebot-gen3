"""Mandatory trainers derived from the ROM's geometry, shaped like registry checkpoints so existing consumers read them unchanged.

A *gate* is a trainer whose sight line alone cuts a map's walk from where a road enters it to where a road leaves it
(``StaticPortReachability.gate_trainers``). Nothing here names a trainer: it is tiles, trainer templates and the campaign's recorded
defeats. A gate has no clearance fact; it is cleared when the trainer's defeat is recorded (``context.campaign_defeated_trainer_ids``) or
a live object or static template reports it defeated, which the consumers already check.

Provenance: ``source="derived_map_geometry"``. The game and revision are those of the ROM whose map data produced the tiles
(``get_map_metadata``); a trainer id embeds the map, so identities are not shared between games.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DerivedGate:
    """A trainer the map's geometry makes unavoidable. Duck-types the parts of ``TrainerCheckpoint`` the campaign code reads."""

    map_id: tuple[int, int]
    trainer_affordance_id: str
    checkpoint_id: str
    display_name: str = ""
    mandatory: bool = True
    source: str = "derived_map_geometry"
    checkpoint_kind: str = "mandatory_battle"
    clearance_fact: str | None = None
    script_symbol: str | None = None
    alternate_script_symbols: tuple[str, ...] = ()
    party: tuple = ()
    gym_trainer: bool = False
    confidence: str = "derived"
    verification_status: str = "derived_from_rom_geometry"


def _graph():
    from modules.world_navigation import get_world_map_graph

    return get_world_map_graph()


def gates_on_map(map_id, capabilities: frozenset = frozenset()) -> tuple[DerivedGate, ...]:
    """The trainers gating a walk across ``map_id``; empty when the geometry cannot be derived (unknown is not "open")."""

    map_id = getattr(map_id, "value", map_id)
    try:
        trainer_ids = _graph().map_gates(map_id, capabilities)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return ()
    return tuple(
        DerivedGate(map_id=map_id, trainer_affordance_id=trainer_id, checkpoint_id=f"gate:{trainer_id}")
        for trainer_id in trainer_ids
    )


def mandatory_checkpoints_on_map(map_id, registered=()) -> tuple:
    """Registered mandatory checkpoints on ``map_id`` plus the derived gates that no registered checkpoint already names."""

    map_id = getattr(map_id, "value", map_id)
    checkpoints = tuple(
        checkpoint
        for checkpoint in registered
        if getattr(checkpoint, "mandatory", False)
        and getattr(getattr(checkpoint, "map_id", None), "value", getattr(checkpoint, "map_id", None)) == map_id
    )
    known = {getattr(checkpoint, "trainer_affordance_id", None) for checkpoint in checkpoints}
    return checkpoints + tuple(gate for gate in gates_on_map(map_id) if gate.trainer_affordance_id not in known)


__all__ = ["DerivedGate", "gates_on_map", "mandatory_checkpoints_on_map"]
