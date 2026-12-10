"""Where did a supervised run's time go? Game time, wall time, and what blocked the frame loop.

Usage: python tools/run_timing.py [EVENTS.jsonl]   (default: the newest supervised_run_root()/*.events.jsonl)

Reads the run's event log and, for battle time, the log's ``NUZLOCKE_BATTLE_BOUNDARY`` lines (a supervised run never reaches the save boundary that writes
the profile's ``nuzlocke_events.json``, which is only the fallback; the profile has the same name as the log). It reports:

* **battles**: game time in battle by kind (training, trainer, capture, flee), and decisions and frames per decision;
* **waiting on workers**: the wall time of the source-evaluation waits (``CAMPAIGN_SOURCE_EVALUATION_POOL``) and, as game time, what they cost
  unthrottled versus at real-time pace (waits are paced to 1x since 2026-11-30, so the second number is the honest one);
* **blocking**: frame stalls and slow controller steps (wall time the frame loop did nothing), and the function that holds most of the stall time;
* **frame rate**: average frames per wall second.

Numbers are estimates from the log, not a profiler; they are meant to be compared between runs.
"""

from __future__ import annotations

import bisect
import collections
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules.local_settings import supervised_run_root  # noqa: E402

FRAMES_PER_SECOND = 60.0


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return rows


def _number(text: str | None, pattern: str, default: float = 0.0) -> float:
    match = re.search(pattern, text or "")
    return float(match.group(1)) if match else default


def battle_report(events: list[dict], nuzlocke_events: list[dict]) -> dict:
    """Game frames in battle by kind, from the Nuzlocke ``BattleStarted``/``BattleEnded`` pairs joined to the log's ``BATTLE_KIND``."""

    def kind(event):
        return event.get("type") or ""

    starts = [event["frame"] for event in nuzlocke_events if kind(event) == "BattleStarted"]
    ends = [event["frame"] for event in nuzlocke_events if kind(event) == "BattleEnded"]
    if not starts or not ends:
        # A supervised run never reaches a save boundary, so the profile's event store stays empty; the run's own log carries the boundaries.
        logged = [row for row in events if row["kind"] == "NUZLOCKE_BATTLE_BOUNDARY"]
        starts = sorted(int(row["frame"]) for row in logged if row.get("fields", {}).get("event") == "BattleStarted")
        ends = sorted(int(row["frame"]) for row in logged if row.get("fields", {}).get("event") == "BattleEnded")
    decisions = sorted(int(row.get("frame") or 0) for row in events if row["kind"] == "BATTLE_ROOTS")
    totals: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0, 0])  # battles, frames, decisions
    counted: set[int] = set()
    for row in events:
        if row["kind"] != "BATTLE_KIND":
            continue
        frame = int(row.get("frame") or 0)
        index = bisect.bisect_right(starts, frame) - 1
        if index < 0 or index >= len(ends) or not (starts[index] <= frame <= ends[index] + 50):
            continue
        # BATTLE_KIND is logged for each opposing Pokemon, not each battle: a trainer's second and third Pokemon repeat the line. A battle is
        # counted once, under the kind of its first line (supervised run 112455: the Pewter gym's 4 trainer battles read as 12 lines).
        if index in counted:
            continue
        counted.add(index)
        entry = totals[str(row.get("fields", {}).get("kind"))]
        entry[0] += 1
        entry[1] += ends[index] - starts[index]
        entry[2] += bisect.bisect_right(decisions, ends[index]) - bisect.bisect_left(decisions, starts[index])
    return {
        name: {
            "battles": n,
            "frames": frames,
            "decisions": turns,
            "frames_per_decision": frames / turns if turns else None,
        }
        for name, (n, frames, turns) in totals.items()
    }


def planning_report(events: list[dict]) -> dict:
    """How long the battle menu waited for the background plan (``BATTLE_PLAN_LATENCY``): count, total, median, p90, worst."""

    walls = sorted(
        _number(row.get("text"), r"wall_s=([\d.]+)") for row in events if row["kind"] == "BATTLE_PLAN_LATENCY"
    )
    frames = [_number(row.get("text"), r"frames=(\d+)") for row in events if row["kind"] == "BATTLE_PLAN_LATENCY"]
    if not walls:
        return {"plans": 0}
    return {
        "plans": len(walls),
        "total_wall_seconds": sum(walls),
        "median_wall_seconds": walls[len(walls) // 2],
        "p90_wall_seconds": walls[int(len(walls) * 0.9)],
        "max_wall_seconds": walls[-1],
        "total_frames": sum(frames),
    }


def waiting_report(events: list[dict], total_frames: int, wall_seconds: float) -> dict:
    waits = [
        _number(row.get("text"), r"wall_s=([\d.]+)")
        for row in events
        if row["kind"] == "CAMPAIGN_SOURCE_EVALUATION_POOL"
    ]
    fps = total_frames / wall_seconds if wall_seconds else 0.0
    return {
        "source_evaluation_waits": len(waits),
        "wall_seconds": sum(waits),
        "game_seconds_if_unthrottled": sum(waits) * fps / FRAMES_PER_SECOND,
        "game_seconds_at_real_time": sum(waits),
    }


def blocking_report(events: list[dict]) -> dict:
    stalls = [row for row in events if row["kind"] == "FRAME_STALL"]
    by_function: collections.Counter = collections.Counter()
    for row in stalls:
        duration = float(row.get("fields", {}).get("duration_s", 0) or 0)
        first = re.sub(r"^\d+%\s*", "", str(row.get("fields", {}).get("stacks", "")).strip("[]").split(" || ")[0])
        function = next(
            (
                re.sub(r":\d+$", "", frame.strip())
                for frame in first.split(" <- ")
                if frame.strip().startswith("modules.")
                and not any(skip in frame for skip in ("stutter_trace", "__create_fn__", "__hash__", "__eq__"))
            ),
            "(unattributed)",
        )
        by_function[function] += duration
    slow = [
        float(row.get("fields", {}).get("elapsed_s", 0) or 0)
        for row in events
        if row["kind"] == "CAMPAIGN_CONTROLLER_SLOW_STEP"
    ]
    return {
        "frame_stalls": len(stalls),
        "frame_stall_seconds": sum(by_function.values()),
        "top_stall_functions": by_function.most_common(3),
        "slow_controller_steps": len(slow),
        "slow_controller_step_seconds": sum(slow),
    }


def summarize(events: list[dict], nuzlocke_events: list[dict] | None = None) -> dict:
    frames = max((int(row.get("frame") or 0) for row in events), default=0)
    monos = [row["mono"] for row in events if isinstance(row.get("mono"), (int, float))]
    wall = (max(monos) - min(monos)) if monos else 0.0
    report = {
        "game_minutes": frames / FRAMES_PER_SECOND / 60,
        "wall_minutes": wall / 60,
        "frames_per_wall_second": frames / wall if wall else None,
        "waiting": waiting_report(events, frames, wall),
        "planning": planning_report(events),
        "blocking": blocking_report(events),
    }
    battles = battle_report(events, nuzlocke_events or [])
    if battles:
        report["battles"] = battles
    else:
        report["battles_unavailable"] = (
            "no battle start/end events: the profile's nuzlocke_events.json is empty (a supervised run never reaches a save boundary) "
            "and the log has no NUZLOCKE_BATTLE_BOUNDARY lines (runs before 2026-12-10 did not write them)"
        )
    return report


def format_report(report: dict) -> str:
    lines = [
        "game time %.0f min | wall time %.1f min | %.0f frames per wall second"
        % (report["game_minutes"], report["wall_minutes"], report["frames_per_wall_second"] or 0)
    ]
    if report.get("battles_unavailable"):
        lines.append("battles: " + report["battles_unavailable"])
    battles = report.get("battles")
    if battles:
        total = sum(entry["frames"] for entry in battles.values())
        lines.append(
            "battles: %.0f game min (%.0f%% of the run)"
            % (total / FRAMES_PER_SECOND / 60, 100 * total / max(1, report["game_minutes"] * FRAMES_PER_SECOND * 60))
        )
        for name, entry in sorted(battles.items(), key=lambda item: -item[1]["frames"]):
            per = entry["frames_per_decision"]
            lines.append(
                "  %-16s %4d battles  %6.1f game min  mean %5.0f frames  %s"
                % (
                    name,
                    entry["battles"],
                    entry["frames"] / FRAMES_PER_SECOND / 60,
                    entry["frames"] / entry["battles"],
                    ("%.0f frames/decision" % per) if per else "",
                )
            )
    wait = report["waiting"]
    lines.append(
        "worker waits: %d, %.0f s wall; as game time %.1f min unthrottled vs %.1f min at real-time pace"
        % (
            wait["source_evaluation_waits"],
            wait["wall_seconds"],
            wait["game_seconds_if_unthrottled"] / 60,
            wait["game_seconds_at_real_time"] / 60,
        )
    )
    plan = report.get("planning") or {}
    if plan.get("plans"):
        lines.append(
            "battle plans: %d, %.0f s wall waiting at the menu (median %.2f s, p90 %.2f s, worst %.1f s), %.1f game min of frames"
            % (
                plan["plans"],
                plan["total_wall_seconds"],
                plan["median_wall_seconds"],
                plan["p90_wall_seconds"],
                plan["max_wall_seconds"],
                plan["total_frames"] / FRAMES_PER_SECOND / 60,
            )
        )
    block = report["blocking"]
    lines.append(
        "blocking: %d frame stalls = %.0f s wall; %d slow controller steps = %.0f s wall"
        % (
            block["frame_stalls"],
            block["frame_stall_seconds"],
            block["slow_controller_steps"],
            block["slow_controller_step_seconds"],
        )
    )
    for function, seconds in block["top_stall_functions"]:
        lines.append("  %6.0f s  %s" % (seconds, function))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv:
        path = Path(argv[0])
    else:
        candidates = sorted(supervised_run_root().glob("*.events.jsonl"), key=lambda item: item.stat().st_mtime)
        if not candidates:
            print("no event logs found")
            return 1
        path = candidates[-1]
    events = load_jsonl(path)
    profile = Path("profiles") / path.name.removesuffix(".events.jsonl") / "nuzlocke_events.json"
    nuzlocke = load_jsonl(profile) if profile.exists() else None
    print(path)
    print(format_report(summarize(events, nuzlocke)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
