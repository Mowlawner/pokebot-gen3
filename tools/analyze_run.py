"""Summarize a campaign run from its structured event log (events.jsonl) or, failing that, its console log.

Usage: python tools/analyze_run.py PATH [--tail N]

Prints the elapsed span, the event kinds by count, the longest stalls and slow steps with their wall-clock times, the
frame rate between FRAME_STALL/SLOW_RATE records, and the last events. Reading a run no longer needs regular
expressions over Rich panels.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path


def load_events(path: Path) -> list[dict]:
    events = []
    text = path.read_text(errors="replace")
    if path.suffix == ".jsonl":
        for line in text.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        return events
    flat = " ".join(text.split("\n"))
    for match in re.finditer(r"\b([A-Z][A-Z0-9]*_[A-Z0-9_]+): ([^╭│╰]{0,600})", flat):
        events.append(
            {
                "kind": match.group(1),
                "text": match.group(2),
                "fields": dict(re.findall(r"(\w+)=('[^']*'|\S+)", match.group(2))),
            }
        )
    return events


def number(fields: dict, key: str) -> float | None:
    try:
        return float(str(fields.get(key, "")).strip("'s"))
    except ValueError:
        return None


def summarize(events: list[dict], tail: int = 8) -> str:
    out = []
    kinds = Counter(event["kind"] for event in events)
    stamps = [datetime.fromisoformat(event["t"]) for event in events if "t" in event]
    if stamps:
        out.append(
            f"span: {stamps[0].astimezone():%H:%M:%S} -> {stamps[-1].astimezone():%H:%M:%S} ({(stamps[-1] - stamps[0]).total_seconds():.0f} s), {len(events)} events"
        )
    out.append("kinds: " + ", ".join(f"{kind}={count}" for kind, count in kinds.most_common(14)))
    slow = []
    for event in events:
        fields = event.get("fields", {})
        seconds = number(fields, "duration_s") if event["kind"] == "FRAME_STALL" else number(fields, "elapsed_s")
        if seconds is not None and event["kind"] in {"FRAME_STALL", "CAMPAIGN_CONTROLLER_SLOW_STEP"}:
            slow.append(
                (seconds, event["kind"], event.get("frame"), event.get("t", "")[11:19], fields.get("objective", ""))
            )
    if slow:
        out.append("longest stalls / slow steps:")
        for seconds, kind, frame, when, objective in sorted(slow, reverse=True)[:6]:
            out.append(f"  {seconds:6.1f}s {kind:32s} frame={frame} at {when} {objective}")
    rates = [
        (number(e["fields"], "fps"), number(e["fields"], "best_recent")) for e in events if e["kind"] == "SLOW_RATE"
    ]
    rates = [(a, b) for a, b in rates if a is not None and b]
    if rates:
        out.append(
            f"slow-rate windows: {len(rates)}, lowest {min(a for a, _ in rates):.0f} fps, median ratio {sorted(a / b for a, b in rates)[len(rates) // 2]:.2f}"
        )
    for flag in (
        "CAMPAIGN_NO_PROGRESS",
        "CAMPAIGN_RECOVERY_STALLED",
        "CAMPAIGN_TACTICAL_EXCEPTION",
        "CAMPAIGN_CONTROLLER_STALLED",
    ):
        if kinds.get(flag):
            out.append(f"WARNING {flag} x{kinds[flag]}")
    out.append("last events:")
    for event in events[-tail:]:
        out.append(f"  {event.get('t', '')[11:19]} {event['kind']}: {event.get('text', '')[:110]}")
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    arguments = sys.argv[1:]
    tail = int(arguments[arguments.index("--tail") + 1]) if "--tail" in arguments else 8
    print(summarize(load_events(Path(arguments[0])), tail))
