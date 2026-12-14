"""Time the per-object geometry work of one overworld perception, offline.

Usage: PYTHONPATH=. python tools/profile_perception.py [tiles] [trainers]

Builds a map-sized tile tuple and a set of trainers and calls the same three functions
``_perceive_overworld_uncached`` calls for every object each frame. Route 103 has a few thousand tiles and a dozen
objects; run 38's rate sampler caught the main thread inside these functions in its slowest windows.
"""

from __future__ import annotations

import sys
import time

from modules.map_path import Direction
from modules.overworld import (
    ObjectObservation,
    TileObservation,
    resolve_object_activation_positions,
    trainer_engagement_locations,
    trainer_hazard_locations,
)

MAP = (0, 18)


def build(width: int, height: int, trainers: int):
    tiles = tuple(
        TileObservation((MAP, (x, y)), False, frozenset(Direction)) for y in range(height) for x in range(width)
    )
    objects = tuple(
        ObjectObservation(
            index + 1,
            (MAP, (3 + index * 2 % (width - 6), 5 + (index * 7) % (height - 10))),
            script=f"Trainer{index}",
            facing="South",
            movement_type="FACE_DOWN",
            trainer_type="Normal",
            trainer_range=4,
            trainer_defeated=False,
        )
        for index in range(trainers)
    )
    return tiles, objects


def one_frame(tiles, objects, size):
    for trainer in objects:
        resolve_object_activation_positions(trainer, objects, tiles, size)
        trainer_hazard_locations(trainer, tiles, objects)
        trainer_engagement_locations(trainer, tiles, objects)


if __name__ == "__main__":
    width_height = (60, 60)
    tiles_count = int(sys.argv[1]) if len(sys.argv) > 1 else 3600
    trainers = int(sys.argv[2]) if len(sys.argv) > 2 else 12
    width = 60
    height = max(20, tiles_count // width)
    tiles, objects = build(width, height, trainers)
    frames = 30
    started = time.perf_counter()
    for _ in range(frames):
        one_frame(tiles, objects, (width, height))
    per_frame_ms = (time.perf_counter() - started) / frames * 1000
    print(
        f"{len(tiles)} tiles, {trainers} trainers: {per_frame_ms:.1f} ms per perception frame ({1000 / 16.7:.0f} ms = 1 frame at 60 fps)"
    )
