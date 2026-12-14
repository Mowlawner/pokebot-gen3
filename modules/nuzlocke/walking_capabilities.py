"""The field moves the campaign currently holds, in the vocabulary the port check uses (``WorldMapGraph.walking_cost``).

Only Surf changes the static walking model today; it is held when the Balance Badge and the move are both observed (the same fact
the encounter catalog uses for surf encounters). Unknown stays "not held": a walk is never planned on a move that was not observed.
"""

from __future__ import annotations


def walking_capabilities(campaign_state) -> frozenset:
    if campaign_state is None:
        return frozenset()
    try:
        from .encounter_catalog import EncounterMethod, campaign_encounter_methods

        return (
            frozenset({"surf"}) if EncounterMethod.SURF in campaign_encounter_methods(campaign_state) else frozenset()
        )
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, IndexError):
        return frozenset()


def current_walking_capabilities() -> frozenset:
    """``walking_capabilities`` of the live runtime state; empty when it cannot be read."""

    try:
        from .campaign_controller import runtime_campaign_state

        return walking_capabilities(runtime_campaign_state())
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return frozenset()
