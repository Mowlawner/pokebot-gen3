"""Print a run's money ledger from its chronicle: balance at each milestone, income and spending by cause.

python tools/money_ledger.py profiles/<profile>          # reads chronicle.jsonl, else chronicle.pending.jsonl
"""

import json
import sys
from collections import defaultdict
from pathlib import Path


def read_entries(profile: Path) -> list[dict]:
    for name in ("chronicle.jsonl", "chronicle.pending.jsonl"):
        path = profile / name
        if path.exists():
            return [json.loads(line) for line in path.read_text().splitlines() if line.strip().startswith("{")]
    return []


def summarise(entries: list[dict]) -> dict:
    """``{"income": {cause: total}, "spending": {cause: total}, "milestones": [(kind, label, balance, game_seconds)]}``."""

    income: dict = defaultdict(int)
    spending: dict = defaultdict(int)
    milestones = []
    for entry in entries:
        details = entry.get("details") or {}
        if entry.get("kind") == "money_changed":
            bucket = income if details["delta"] > 0 else spending
            bucket[details["cause"]] += abs(details["delta"])
        elif "balance" in details and entry.get("kind") in ("badge_earned", "story_milestone", "trainer_defeated"):
            label = details.get("badge") or details.get("fact") or details.get("trainer")
            milestones.append((entry["kind"], label, details["balance"], entry.get("game_seconds")))
    return {"income": dict(income), "spending": dict(spending), "milestones": milestones}


def main(argv: list[str]) -> int:
    entries = read_entries(Path(argv[1])) if len(argv) > 1 else []
    if not entries:
        print("no chronicle entries found")
        return 1
    summary = summarise(entries)
    print("income  ", summary["income"], "total", sum(summary["income"].values()))
    print("spending", summary["spending"], "total", sum(summary["spending"].values()))
    for kind, label, balance, seconds in summary["milestones"]:
        print(f"  {seconds:>9}s  {kind:<16} {label}: ${balance}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
