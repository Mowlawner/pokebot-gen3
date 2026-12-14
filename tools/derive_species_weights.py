"""Derive national-dex species weights (hectograms) from a pret pokeemerald checkout.

Usage: python tools/derive_species_weights.py /path/to/pokeemerald > modules/data/species_weights.json

Low Kick's power is a function of the target's Pokédex weight, which the species table does not carry.  The
entries in ``gPokedexEntries`` appear in national-dex order, so the position of an entry is its dex number.
Pokédex weights are identical in Ruby, Sapphire and Emerald; the source revision is recorded in the output.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    root = Path(argv[1])
    text = (root / "src/data/pokemon/pokedex_entries.h").read_text()
    entries = re.findall(r"\[(NATIONAL_DEX_\w+)\]\s*=\s*\{.*?\.weight = (\d+),", text, flags=re.S)
    weights = {}
    for number, (_, weight) in enumerate(entries):
        if number:
            weights[str(number)] = int(weight)
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short=9", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    json.dump(
        {"source": f"pret/pokeemerald@{revision}", "unit": "hectogram", "weights": weights},
        sys.stdout,
        indent=1,
        sort_keys=True,
    )
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
