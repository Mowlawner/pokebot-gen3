"""The shapes of a game's campaign registry (bosses, milestone objectives, execution contracts, boss progression).

They were born in ``emerald_campaign_registry`` and kept their ``Emerald`` names, but nothing in them is Emerald's: Ruby, Sapphire, FireRed and LeafGreen fill the same
records. They live here so a second game's registry does not import the first game's module (``tests/test_game_data.py`` forbids that); the Emerald module re-exports them.
"""

from __future__ import annotations

from dataclasses import dataclass

from modules.goals import Goal, SemanticTarget

from .campaign_state import FactStatus


@dataclass(frozen=True, slots=True)
class EmeraldBossDefinition:
    """ROM-specific metadata for one implemented Emerald boss objective."""

    boss_id: str
    objective_id: str
    display_name: str
    level_cap: int
    completion_fact: str
    # The level preparation aims for: the boss's highest level, which is also the level cap (grinding the party to the cap is
    # common practice; owner 2026-11-20). ``minimum_level`` is the boss's lowest level: nobody should go in below it.
    preparation_level: int = 0
    minimum_level: int = 0


@dataclass(frozen=True, slots=True)
class EmeraldBossProgression:
    """Observed status of the next boss in the registered Emerald sequence."""

    active_boss: EmeraldBossDefinition | None
    status: FactStatus


@dataclass(frozen=True, slots=True)
class EmeraldObjectiveDefinition:
    """ROM-owned completion and availability facts for one objective."""

    objective_id: str
    completion_fact: str
    semantic_target: str | None = None
    availability_facts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EmeraldCapabilityDefinition:
    """Registry-owned execution contract for an Emerald objective.

    The campaign selector remains generic: it chooses an objective ID.  This
    table is the ROM capability registry that tells the execution adapter
    which observation-driven executor owns that ID and, where useful, which
    semantic target should be used for readiness/navigation.
    """

    objective_id: str
    capability_id: str = "emerald_observation"
    semantic_target: SemanticTarget | None = None
    readiness_goal: Goal | None = None
    preparation_level: int | None = None
