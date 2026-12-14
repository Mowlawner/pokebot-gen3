"""Measure the frame loop on captured states: per-frame work, slow windows, and what the slow frames were doing.

Usage:
    python tools/frame_bench.py run STATE.ss1 [STATE.ss1 ...] --source-profile PROFILE [--frames 6600] [--warmup 600] [--repeats 3] [--attribute]
                                [--out RESULT.json] [--label NAME]
    python tools/frame_bench.py compare BEFORE.json AFTER.json

``run`` copies each state into a throwaway profile (``profiles/_bench_<state>``: the source profile's ``metadata.yml``, the state as
``current_state.ss1`` and its ``<state>.nuzlocke_events.json`` companion as ``nuzlocke_events.json``), starts the real bot on it in a fresh
process (Campaign Progression, headless, unthrottled, ``--no-save-state``, the supervised runner's sampler environment) and stops it after
``--frames`` main-loop frames. Each process records every frame's *work* (the frame-time log's definition: the loop interval minus the
emulator's deliberate pacing) and reports:

* the frame-work median, p95, p99 and max, and the frames over 16.7, 50 and 100 ms;
* slow windows: 2 s wall windows whose frame rate is below 0.7 of the best of the previous 15 (the supervised runner's ``SLOW_RATE`` rule,
  ``modules.stall_sampler.RateSampler``), and how many are below 0.25 of it (the runner's invariant);
* with ``--attribute``: a sampler (every 2 ms, all threads) bills each slow frame's time over the 16.7 ms budget to what the frame thread was
  running (battle-plan search, route-cut probe, route search, navigation tile loads, pickup pricing, console, emulator, ...), and counts which
  *other* threads were running Python during slow frames, which is how interpreter-lock contention from a worker shows up. The sampler costs
  frame time itself, so timing comparisons use runs without it.

The numbers are this machine's; compare runs made here, before and after a change, on the same states.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUDGET_S = 1 / 60
WINDOW_S = 2.0
SLOW_RATIO = 0.7
INVARIANT_RATIO = 0.25
MIN_BEST_FPS = 20.0

# First match wins, scanning the frame thread's stack from the innermost frame outwards. Substrings of "module.function".
CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("console/logging", ("rich.", "modules.console.", "modules.event_log.", "modules.narrator.")),
    ("route-cut probe", ("route_cut", "RouteCut", "cuts_route", "_probe_route")),
    ("pickup pricing", ("pickup_tasks.", "item_pickup", "map_items.")),
    (
        "battle-plan search",
        ("battle_expectiminimax", "battle_planner", "battle_search", "battle_simulator", "damage_calc"),
    ),
    (
        "readiness/boss assessment",
        ("trainer_readiness", "battle_readiness", "boss_plan", "trainer_preparation", "encounter_outlook"),
    ),
    (
        "navigation tile loads",
        (
            "navigation.NavigationTileCache",
            "navigation._TileCache",
            "navigation.prewarm_navigation_tiles",
            "navigation.static_navigation_tile_snapshot",
            "overworld.prewarm_static_map_observation",
            "overworld._static",
            "map.get_map_data",
            "map_data.",
            "map_warmer",
        ),
    ),
    ("route search", ("world_navigation", "navigation.", "map_path", "pathfinding", "astar", "route_cost")),
    ("campaign planning", ("modules.nuzlocke.", "modules.modes.campaign")),
    ("emulator", ("modules.libmgba.", "mgba.")),
)
IDLE_TOP = ("threading.", "queue.", "concurrent.futures.", "selectors.", "multiprocessing.connection", "socket.")
# Diagnostic threads that sleep in their own loop (their top Python frame is the loop, not a wait): never counted as competing work.
DIAGNOSTIC_THREADS = ("rate-sampler", "stall-sampler", "frame-bench-sampler", "frame-time-sampler", "exit-with-parent")


def categorize(stack: tuple[str, ...]) -> str:
    for frame in stack:
        for name, needles in CATEGORIES:
            if any(needle in frame for needle in needles):
                return name
    return "other: " + (stack[0].rsplit(":", 1)[0] if stack else "?")


def percentile(ordered: list[float], fraction: float) -> float:
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))] if ordered else 0.0


def slow_windows(ends: list[float]) -> tuple[int, int, list[float]]:
    """(slow windows, windows under the invariant ratio, per-window fps) from the wall-clock end of every frame."""

    if not ends:
        return 0, 0, []
    windows, start, count = [], ends[0], 0
    for end in ends[1:]:
        count += 1
        if end - start >= WINDOW_S:
            windows.append(count / (end - start))
            start, count = end, 0
    slow = under = 0
    for index, fps in enumerate(windows):
        best = max(windows[max(0, index - 15) : index], default=0.0)
        if best >= MIN_BEST_FPS and fps < SLOW_RATIO * best:
            slow += 1
            if fps < INVARIANT_RATIO * best:
                under += 1
    return slow, under, windows


# --- the bot process ------------------------------------------------------------------------------------------------------------------


def _digest(value) -> str:
    return hashlib.sha256(repr(value).encode()).hexdigest()[:20]


def record_decisions(decisions: list) -> None:
    """Record every campaign planning decision with a digest of its whole input (``POKEBOT_BENCH_DECISIONS=1``).

    ``plan_campaign(state)`` is keyed by the full ``CampaignState``; the preparation goals (the grass tile or trainer a preparation walks to)
    by their arguments, with the overworld snapshot they read. Two runs of one state, one per planning-route mode, then agree when every
    input digest they share maps to the same decision; the frames at which the decisions were made are not compared.
    """

    from modules.context import context
    from modules.modes import campaign as campaign_mode
    from modules.nuzlocke import resource_runtime
    from modules.world_navigation import planning_route_mode

    def wrap(module, name, kind, key_of, summary_of):
        original = getattr(module, name)

        def wrapped(*args, **kwargs):
            result = original(*args, **kwargs)  # a held pass raises out of here: only finished decisions are recorded
            entry = {
                "kind": kind,
                "mode": planning_route_mode(),
                "frame": getattr(context, "frame", None),
                "input": _digest(key_of(*args, **kwargs)),
                "decision": summary_of(result),
            }
            if args and dataclasses.is_dataclass(args[0]):
                # Per-field digests of the first argument, to see which input differs when two runs share none.
                entry["fields"] = {
                    field.name: _digest(getattr(args[0], field.name)) for field in dataclasses.fields(args[0])
                }
            decisions.append(entry)
            return result

        setattr(module, name, wrapped)

    def selection_summary(selection):
        objective = getattr(selection, "objective", None)
        return {
            "objective": getattr(objective, "objective_id", None),
            "status": getattr(getattr(selection, "status", None), "value", None),
            "reason": getattr(selection, "reason", None),
            "frontier": list(getattr(selection, "frontier_objective_ids", ()) or ()),
            "portfolio": _digest(getattr(selection, "encounter_portfolio", ())),
            "diagnostics": _digest(getattr(selection, "selection_diagnostics", ())),
        }

    def overworld_key(overworld):
        return (
            getattr(overworld, "map_id", None),
            getattr(overworld, "player_coordinates", None),
            getattr(overworld, "facing", None),
            repr(getattr(overworld, "objects", None)),
        )

    def state_key(state, *a, **k):
        # The session id is minted per process; it names the run, it is not a game input (and is the same in both modes). The selection
        # also reads two controller facts outside the state, the ones ``_select_campaign`` adds to its own cache key.
        extra = (
            repr(getattr(context, "campaign_restock_deferral", None)),
            repr(sorted(getattr(context, "campaign_blocked_objectives", None) or ())),
        )
        if dataclasses.is_dataclass(state):
            fields = [
                (field.name, getattr(state, field.name))
                for field in dataclasses.fields(state)
                if field.name not in ("session_id", "known_session_ids")
            ]
            return (repr(fields), extra, a, k)
        return (repr(state), extra, a, k)

    wrap(campaign_mode, "plan_campaign", "plan_campaign", state_key, selection_summary)
    for name in ("_preparation_navigation_goal", "_preparation_goal_for_area"):
        wrap(
            resource_runtime,
            name,
            name,
            lambda overworld, *a, **k: (overworld_key(overworld), a, sorted(k.items())),
            lambda result: repr(result),
        )


def child(out: Path, frames: int, attribute: bool, bot_args: list[str]) -> int:
    """Run pokebot.py in this process with a recorder on the frame-time log's hooks; stop after ``frames`` frames."""

    import runpy
    import threading

    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    from modules import frame_time_log

    works: list[float] = []
    ends: list[float] = []
    slow_frames: list[tuple[float, float, float]] = []  # (start, end, work)
    samples: list[tuple[float, str, tuple[str, ...]]] = []
    state = {"start": None, "pacing": 0.0, "n": 0, "main": None, "began": time.perf_counter()}
    stop = threading.Event()

    def sampler() -> None:
        names: dict[int, str] = {}
        while not stop.is_set():
            time.sleep(0.002)
            main = state["main"]
            if main is None:
                continue
            now = time.perf_counter()
            for ident, frame in sys._current_frames().items():
                if ident == threading.get_ident():
                    continue
                if ident not in names:
                    names = {thread.ident: thread.name for thread in threading.enumerate()}
                stack = []
                while frame is not None and len(stack) < 24:
                    code = frame.f_code
                    stack.append(
                        f"{frame.f_globals.get('__name__', '?')}.{getattr(code, 'co_qualname', code.co_name)}:{frame.f_lineno}"
                    )
                    frame = frame.f_back
                samples.append((now, "main" if ident == main else names.get(ident, str(ident)), tuple(stack)))
            if len(samples) > 2_000_000:
                del samples[:1_000_000]

    original_init = frame_time_log.FrameTimeLog.__init__

    def init(self, output, threshold_ms=frame_time_log.DEFAULT_THRESHOLD_MS, **kwargs):  # noqa: ANN001
        # The frame-time log's own sampler and SLOW_FRAME rows stay off: this recorder keeps every frame instead.
        original_init(self, output, 10_000_000.0, **{**kwargs, "sample": False})

    decisions: list[dict] = []

    def start_frame(self, frame_number):  # noqa: ANN001
        now = time.perf_counter()
        if state["main"] is None:
            state["main"] = threading.get_ident()
            if os.environ.get("POKEBOT_BENCH_DECISIONS") == "1":
                record_decisions(decisions)
            if attribute:
                threading.Thread(target=sampler, name="frame-bench-sampler", daemon=True).start()
        if state["start"] is not None:
            work = max(0.0, now - state["start"] - state["pacing"])
            works.append(work)
            ends.append(now)
            if work > BUDGET_S:
                slow_frames.append((state["start"], now, work))
        state["n"] += 1
        state["pacing"] = 0.0
        if state["n"] > frames:
            stop.set()
            finish()
            raise KeyboardInterrupt  # the headless loop's clean exit; --no-save-state writes nothing
        state["start"] = time.perf_counter()

    def after_emulator(self, pacing_seconds=0.0):  # noqa: ANN001
        state["pacing"] = pacing_seconds

    def finish() -> None:
        result = {"frames": len(works), "works": works, "ends": ends, "wall_s": time.perf_counter() - state["began"]}
        if decisions:
            result["decisions"] = decisions
        if attribute:
            result.update(attribute_samples(slow_frames, samples))
        out.write_text(json.dumps(result))

    frame_time_log.FrameTimeLog.__init__ = init
    frame_time_log.FrameTimeLog.start_frame = start_frame
    frame_time_log.FrameTimeLog.after_emulator = after_emulator
    sys.argv = ["pokebot.py", *bot_args, "--frame-time-log"]
    runpy.run_path(str(ROOT / "pokebot.py"), run_name="__main__")
    return 0


def attribute_samples(slow_frames, samples) -> dict:
    """Bill each slow frame's excess over the budget to the frame thread's sampled categories, and count the other threads running then."""

    import bisect

    times = [stamp for stamp, _, _ in samples]
    excess_by_category: Counter = Counter()
    frames_by_category: Counter = Counter()
    concurrent: Counter = Counter()
    stacks_by_category: dict[str, Counter] = defaultdict(Counter)
    unsampled = 0.0
    for start, end, work in slow_frames:
        low, high = bisect.bisect_left(times, start), bisect.bisect_right(times, end)
        main = [stack for _, name, stack in samples[low:high] if name == "main"]
        others = [(name, stack) for _, name, stack in samples[low:high] if name != "main"]
        excess = work - BUDGET_S
        if not main:
            unsampled += excess
            continue
        categories = Counter(categorize(stack) for stack in main)
        for category, count in categories.items():
            excess_by_category[category] += excess * count / len(main)
        frames_by_category[categories.most_common(1)[0][0]] += 1
        for stack in main:
            stacks_by_category[categorize(stack)][" <- ".join(stack[:10])] += 1
        for name, stack in others:
            if stack and not stack[0].startswith(IDLE_TOP) and not name.startswith(DIAGNOSTIC_THREADS):
                prefix = name.rsplit("_", 1)[0]
                concurrent[f"{prefix}: {categorize(stack)}"] += 1
    worst = []
    for start, end, work in sorted(slow_frames, key=lambda item: -item[2])[:6]:
        low, high = bisect.bisect_left(times, start), bisect.bisect_right(times, end)
        main = Counter(stack for _, name, stack in samples[low:high] if name == "main")
        others = Counter(
            name.rsplit("_", 1)[0]
            for _, name, stack in samples[low:high]
            if name != "main"
            and stack
            and not stack[0].startswith(IDLE_TOP)
            and not name.startswith(DIAGNOSTIC_THREADS)
        )
        top = main.most_common(1)[0][0] if main else ()
        worst.append(
            {
                "ms": round(1000 * work, 1),
                "category": categorize(top) if top else "unsampled",
                "stack": " <- ".join(top[:12]),
                "other_threads": dict(others),
            }
        )
    return {
        "worst_frames": worst,
        "excess_s_by_category": dict(excess_by_category),
        "slow_frames_by_main_category": dict(frames_by_category),
        "unsampled_excess_s": unsampled,
        "concurrent_active_samples": dict(concurrent),
        "top_stacks": {
            category: [(stack, count) for stack, count in counter.most_common(4) if stack]
            for category, counter in stacks_by_category.items()
        },
    }


# --- the driver -----------------------------------------------------------------------------------------------------------------------


def prepare_profile(state: Path, source_profile: Path) -> str:
    name = "_bench_" + "".join(ch if ch.isalnum() else "_" for ch in state.stem)[-60:]
    directory = ROOT / "profiles" / name
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    shutil.copy(source_profile / "metadata.yml", directory / "metadata.yml")
    shutil.copy(state, directory / "current_state.ss1")
    companion = state.with_name(state.name + ".nuzlocke_events.json")
    if companion.exists():
        shutil.copy(companion, directory / "nuzlocke_events.json")
        provenance = companion.with_name(companion.name + ".provenance")
        if provenance.exists():
            shutil.copy(provenance, directory / "nuzlocke_events.json.provenance")
    return name


def run_once(
    state: Path,
    source_profile: Path,
    frames: int,
    attribute: bool,
    timeout_s: float,
    keep_events: Path | None = None,
    extra_env: dict | None = None,
) -> dict:
    name = prepare_profile(state, source_profile)
    out = ROOT / "profiles" / name / "bench_result.json"
    event_log = ROOT / "profiles" / name / "events.jsonl"
    env = dict(
        os.environ,
        POKEBOT_STALL_SAMPLER_MS="500",
        POKEBOT_SLOW_RATE_RATIO="0.7",
        POKEBOT_EVENT_LOG=str(event_log),
        POKEBOT_CAPTURE_STALL="0",
        POKEBOT_CAPTURE_BOSS_PLAN="0",
        POKEBOT_CAPTURE_REQUESTS="0",
        **(extra_env or {}),
    )
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "_child",
        str(out),
        str(frames),
        "1" if attribute else "0",
        "--",
    ]
    command += [name, "-m", "Campaign Progression", "-na", "-nt", "--no-save-state", "-s", "0", "-hl", "-nv"]
    started = time.perf_counter()
    completed = subprocess.run(
        command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout_s, text=True
    )
    if not out.exists():
        raise RuntimeError(
            f"{state.name}: the bot stopped before {frames} frames (exit {completed.returncode}): {completed.stderr[-2000:]}"
        )
    result = json.loads(out.read_text())
    result["process_s"] = time.perf_counter() - started
    result["event_kinds"] = event_kinds(event_log)
    if keep_events is not None and event_log.exists():
        keep_events.mkdir(parents=True, exist_ok=True)
        shutil.copy(event_log, keep_events / f"{state.stem}.{int(time.time())}.events.jsonl")
    shutil.rmtree(ROOT / "profiles" / name, ignore_errors=True)
    return result


def event_kinds(path: Path) -> dict:
    counts: Counter = Counter()
    if path.exists():
        for line in path.read_text(errors="replace").splitlines():
            try:
                counts[json.loads(line)["kind"]] += 1
            except (ValueError, KeyError):
                continue
    return dict(counts)


def summarize(works: list[float], ends: list[float], warmup: int = 0) -> dict:
    cold = works[:warmup]
    slow_all, _under_all, _windows_all = slow_windows(ends)
    works, ends = works[warmup:], ends[warmup:]
    ordered = sorted(works)
    slow, under, windows = slow_windows(ends)
    cold_ordered = sorted(cold, reverse=True)
    return {
        "warmup_frames": len(cold),
        "warmup_max_ms": round(1000 * max(cold, default=0.0), 1),
        "warmup_second_ms": round(1000 * cold_ordered[1], 1) if len(cold_ordered) > 1 else 0.0,
        "warmup_over_100ms": sum(1 for w in cold if w > 0.1),
        "slow_windows_incl_warmup": slow_all,
        "warmup_total_s": round(sum(cold), 2),
        "frames": len(works),
        "median_ms": round(1000 * statistics.median(ordered), 3) if ordered else 0.0,
        "p95_ms": round(1000 * percentile(ordered, 0.95), 3),
        "p99_ms": round(1000 * percentile(ordered, 0.99), 3),
        "max_ms": round(1000 * (ordered[-1] if ordered else 0.0), 1),
        "over_16ms": sum(1 for w in works if w > BUDGET_S),
        "over_50ms": sum(1 for w in works if w > 0.05),
        "over_100ms": sum(1 for w in works if w > 0.1),
        "windows": len(windows),
        "slow_windows": slow,
        "windows_under_025": under,
        "mean_fps": round(len(works) / (ends[-1] - ends[0]), 1) if len(ends) > 1 else 0.0,
    }


def command_run(args) -> int:
    source = ROOT / "profiles" / args.source_profile
    report = {"label": args.label, "frames": args.frames, "states": {}}
    for state_path in args.states:
        state = Path(state_path).resolve()
        runs = []
        for repeat in range(args.repeats):
            result = run_once(
                state,
                source,
                args.frames,
                args.attribute,
                args.timeout,
                Path(args.keep_events) if args.keep_events else None,
            )
            summary = summarize(result["works"], result["ends"], args.warmup)
            summary["event_kinds"] = result["event_kinds"]
            for key in (
                "worst_frames",
                "excess_s_by_category",
                "slow_frames_by_main_category",
                "concurrent_active_samples",
                "top_stacks",
                "unsampled_excess_s",
            ):
                if key in result:
                    summary[key] = result[key]
            runs.append(summary)
            print(f"{state.name} #{repeat + 1}: " + " ".join(f"{k}={summary[k]}" for k in TABLE_KEYS), flush=True)
            if args.attribute:
                print_attribution(summary)
        report["states"][state.name] = runs
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1))
    return 0


TABLE_KEYS = (
    "warmup_max_ms",
    "warmup_second_ms",
    "warmup_over_100ms",
    "slow_windows_incl_warmup",
    "median_ms",
    "p95_ms",
    "p99_ms",
    "max_ms",
    "over_16ms",
    "over_100ms",
    "slow_windows",
    "windows_under_025",
    "mean_fps",
)


def print_attribution(summary: dict) -> None:
    excess = summary.get("excess_s_by_category", {})
    total = sum(excess.values()) or 1.0
    print("  time over budget in slow frames, by what the frame thread ran:")
    for category, seconds in sorted(excess.items(), key=lambda item: -item[1])[:10]:
        print(f"    {seconds:7.2f} s {100 * seconds / total:5.1f}%  {category}")
    print(f"    unsampled: {summary.get('unsampled_excess_s', 0.0):.2f} s")
    for frame in summary.get("worst_frames", []):
        print(
            f"  worst {frame['ms']:8.1f} ms [{frame['category']}] others={frame['other_threads']}\n      {frame['stack'][:400]}"
        )
    concurrent = summary.get("concurrent_active_samples", {})
    if concurrent:
        print("  other threads running Python during slow frames (samples):")
        for name, count in sorted(concurrent.items(), key=lambda item: -item[1])[:8]:
            print(f"    {count:7d}  {name}")


def command_compare(args) -> int:
    before, after = json.loads(Path(args.before).read_text()), json.loads(Path(args.after).read_text())
    print(f"{'state':58} {'metric':18} {'before':>10} {'after':>10}")
    for state, runs in before["states"].items():
        if state not in after["states"]:
            continue
        for key in TABLE_KEYS:
            values_b = [run[key] for run in runs if key in run]
            values_a = [run[key] for run in after["states"][state] if key in run]
            b = statistics.median(values_b) if values_b else "-"
            a = statistics.median(values_a) if values_a else "-"
            print(f"{state[:58]:58} {key:18} {b:10} {a:10}")
        print()
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "_child":
        split = sys.argv.index("--")
        out, frames, attribute = sys.argv[2], int(sys.argv[3]), sys.argv[4] == "1"
        return child(Path(out), frames, attribute, sys.argv[split + 1 :])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("states", nargs="+")
    run.add_argument(
        "--source-profile", required=True, help="profile under profiles/ whose metadata.yml (ROM) the states belong to"
    )
    run.add_argument("--frames", type=int, default=6600)
    run.add_argument("--repeats", type=int, default=3)
    run.add_argument(
        "--warmup",
        type=int,
        default=600,
        help="frames after load left out of the statistics (cold caches); reported separately",
    )
    run.add_argument("--attribute", action="store_true")
    run.add_argument("--timeout", type=float, default=900.0)
    run.add_argument("--label", default="")
    run.add_argument(
        "--keep-events", metavar="DIR", help="copy each run's event log (the bot's print_always records) into DIR"
    )
    run.add_argument("--out")
    compare = sub.add_parser("compare")
    compare.add_argument("before")
    compare.add_argument("after")
    args = parser.parse_args()
    return command_run(args) if args.command == "run" else command_compare(args)


if __name__ == "__main__":
    raise SystemExit(main())
