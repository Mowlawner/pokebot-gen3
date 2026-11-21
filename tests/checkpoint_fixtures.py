"""Hand-built trainer checkpoints for tests that need a checkpoint object (the production registry no longer lists Calvin).

Calvin on Route 102 is discovered from the ROM's geometry (``modules/nuzlocke/derived_gates.py``); tests of mechanisms that consume a
checkpoint (readiness, orchestration fallbacks) still need an object to hand them, so this is that object, defined where tests can see it.
"""

from modules.map_data import MapRSE
from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon

ROUTE102_FIRST_POOCHYENA = TrainerCheckpoint(
    checkpoint_id="route102:first_poochyena",
    map_id=MapRSE.ROUTE102.value,
    trainer_affordance_id=f"trainer:{MapRSE.ROUTE102.value}:2",
    display_name="Calvin",
    party=(TrainerPokemon("Poochyena", 5, ("Tackle", "Howl")),),
    mandatory=True,
    checkpoint_kind="mandatory_battle",
    clearance_fact="visited_petalburg",
)


_MODULES_HOLDING_THE_REGISTRY = (
    "modules.trainer_checkpoints",
    "modules.modes.campaign",
    "modules.nuzlocke.resource_runtime",
)


def register_calvin(monkeypatch):
    """Put the hand-built Calvin back into every module that imported the registry by name (for tests of the registry mechanisms)."""

    import importlib

    for name in _MODULES_HOLDING_THE_REGISTRY:
        module = importlib.import_module(name)
        current = getattr(module, "KNOWN_TRAINER_CHECKPOINTS")
        if ROUTE102_FIRST_POOCHYENA not in current:
            monkeypatch.setattr(module, "KNOWN_TRAINER_CHECKPOINTS", (ROUTE102_FIRST_POOCHYENA, *current))
