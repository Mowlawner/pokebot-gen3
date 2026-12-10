"""Start a bot run on a throwaway copy of a profile, watch it, stop it on a stall, and judge it.

Usage:
    python tools/supervised_run.py [--profile diag_prep1_20261105] [--minutes 8] [--speed 0]
                                   [--headless/--window] [--silent-seconds 180] [--check-only EVENTS.jsonl]

What it does:
  1. Copies the profile (skipping the lock file and traces) so no save or save state in the original is touched.
  2. Starts ``pokebot.py`` in Campaign Progression with the samplers on and the structured event log enabled.
  3. Watches the event log. It stops the run when no event has been written for ``--silent-seconds``, when a stall record
     appears (NO_PROGRESS, RECOVERY_STALLED, CONTROLLER_STALLED), or when ``--minutes`` is up.
  4. Prints ``tools/analyze_run.py``'s summary and the invariant verdict; the exit code is 0 only if every invariant holds.
Nothing is deleted. The copy and its logs stay under the supervised run root (``modules/local_settings.py``, default ``/tmp/nuzbot-supervised``).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.analyze_run import load_events, number, summarize  # noqa: E402
from modules.local_settings import supervised_run_root

PYTHON = os.environ.get("POKEBOT_PYTHON", sys.executable)
STOP_KINDS = {
    "CAMPAIGN_NO_PROGRESS",
    "CAMPAIGN_RECOVERY_STALLED",
    "CAMPAIGN_CONTROLLER_STALLED",
    "CAMPAIGN_NO_VALID_ACTION",
}
MAX_STALL_SECONDS = 8.0
MAX_TACTICAL_REPEATS = 8
# A run is stopped, not just flagged, when one tactical failure repeats this many times: run 130522 spent 77 minutes on one (93 repeats, backoff
# 30 s, wild fights resetting the progress watchdog) before anyone looked.
STOP_TACTICAL_REPEATS = 32
MIN_RATE_RATIO = 0.25


def build_command(
    profile: str,
    *,
    speed: int,
    headless: bool,
    event_log: Path,
    on_top: bool = False,
    capture_state_at: str | None = None,
    trace: bool = False,
    battle_animations: bool = True,
    frame_time_log: bool = False,
    verbose_console: bool = False,
) -> tuple[list[str], dict]:
    command = [
        PYTHON,
        "pokebot.py",
        profile,
        "-m",
        "Campaign Progression",
        "-na",
        "-nt",
        "--no-save-state",
        "-s",
        str(speed),
    ]
    if trace:
        command.append("--trace")
    if frame_time_log:
        command.append("--frame-time-log")
    if verbose_console:
        # Opt-in: the Rich panels are diagnostics that the event log already carries, and rendering them showed up in slow frames
        # (200 s replay: 2.3 s of console time in slow frames with them, 22 ms without).
        command.append("--verbose-console")
    if headless:
        command += ["-hl", "-nv"]
    elif on_top:
        command.append("-t")
    env = dict(
        os.environ,
        POKEBOT_STALL_SAMPLER_MS="500",
        POKEBOT_SLOW_RATE_RATIO="0.7",
        POKEBOT_EVENT_LOG=str(event_log),
    )
    if capture_state_at:
        env["POKEBOT_CAPTURE_STATE_AT"] = capture_state_at
    if not battle_animations:
        env["POKEBOT_BATTLE_ANIMATIONS"] = "0"
    return command, env


def captured_states(profile: str, root: Path = Path("profiles")) -> list[Path]:
    """The states a run captured (``--capture-state-at``), newest last."""

    return sorted((root / profile / "states").glob("*_at_*.ss1"))


def manual_mode_entered(events: list[dict]) -> bool:
    """Whether the bot handed control to manual mode after it had been playing (supervised run 12: a battle safety stop).

    Stall and slow-rate records carry the bot's mode. Manual mode slows the emulator to real time and waits for a person, so an unattended
    run in it only burns its time budget; ``Manual`` before the campaign has started (boot) does not count.
    """

    playing = False
    for event in events:
        mode = event.get("fields", {}).get("bot_mode")
        if mode == "Campaign Progression":
            playing = True
        elif mode == "Manual" and playing:
            return True
    return False


def evaluate_invariants(events: list[dict]) -> list[str]:
    """Return the invariants this run broke (empty means it held them all)."""

    broken = []
    for event in events:
        kind, fields = event["kind"], event.get("fields", {})
        if kind in STOP_KINDS:
            broken.append(f"{kind} was reported")
        if kind == "FRAME_STALL":
            seconds = number(fields, "duration_s")
            if seconds is not None and seconds > MAX_STALL_SECONDS:
                broken.append(f"frame stall of {seconds:.1f}s (> {MAX_STALL_SECONDS:.0f}s)")
        if kind == "CAMPAIGN_TACTICAL_EXCEPTION":
            repeats = number(fields, "repeats")
            if repeats is not None and repeats > MAX_TACTICAL_REPEATS:
                broken.append(f"the same tactical failure repeated {repeats:.0f} times")
    if manual_mode_entered(events):
        broken.append("the bot switched to manual mode (a battle safety stop or a manual handover)")
    rates = [
        (number(e.get("fields", {}), "fps"), number(e.get("fields", {}), "best_recent"))
        for e in events
        if e["kind"] == "SLOW_RATE"
    ]
    worst = min((a / b for a, b in rates if a is not None and b), default=1.0)
    if worst < MIN_RATE_RATIO and sum(1 for a, b in rates if a is not None and b and a / b < MIN_RATE_RATIO) > 3:
        broken.append(f"frame rate fell below {MIN_RATE_RATIO:.0%} of its recent best in several windows")
    return list(dict.fromkeys(broken))


def completed_objective(events: list[dict], objectives: frozenset[str]) -> str | None:
    """The first of ``objectives`` that the campaign has reported complete (``CAMPAIGN_OBJECTIVE_COMPLETED``), else ``None``."""

    for event in events:
        if event["kind"] == "CAMPAIGN_OBJECTIVE_COMPLETED":
            objective = event.get("fields", {}).get("objective")
            if objective in objectives:
                return objective
    return None


def should_stop(
    events: list[dict],
    *,
    last_write_age: float,
    silent_seconds: float,
    elapsed: float,
    limit_seconds: float,
    stop_after: frozenset[str] = frozenset(),
) -> str | None:
    done = completed_objective(events, stop_after) if stop_after else None
    if done is not None:
        return f"objective {done} completed"
    if elapsed >= limit_seconds:
        return "time limit reached"
    if last_write_age >= silent_seconds:
        return f"no event for {last_write_age:.0f}s"
    for event in events:
        if event["kind"] in STOP_KINDS:
            return f"{event['kind']} reported"
        if event["kind"] == "CAMPAIGN_TACTICAL_EXCEPTION":
            repeats = number(event.get("fields", {}), "repeats")
            if repeats is not None and repeats >= STOP_TACTICAL_REPEATS:
                return f"the same tactical failure repeated {repeats:.0f} times"
    if manual_mode_entered(events):
        return "bot switched to manual mode"
    return None


def copy_profile(source: str, destination_root: Path) -> str:
    stamp = datetime.now().strftime("%m%d_%H%M%S")
    name = f"supervised_{stamp}"
    target = Path("profiles") / name
    shutil.copytree(
        Path("profiles") / source,
        target,
        ignore=shutil.ignore_patterns(".pokebot.lock", "stutter_trace.jsonl", "events.jsonl"),
    )
    return name


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", default="diag_prep1_20261105")
    parser.add_argument("--minutes", type=float, default=8.0)
    parser.add_argument("--speed", type=int, default=0)
    parser.add_argument(
        "--verbose-console",
        action="store_true",
        help="render the diagnostic Rich panels (off by default: they cost frame time)",
    )
    parser.add_argument("--window", action="store_true", help="show the emulator window (default: headless)")
    parser.add_argument(
        "--on-top", action="store_true", help="keep the emulator window on top (passes -t; windowed runs only)"
    )
    parser.add_argument(
        "--capture-state-at",
        metavar="OBJECTIVE[,OBJECTIVE]",
        help="save the emulator state (and commit the Nuzlocke events) the first time the campaign selects each objective id, "
        "e.g. defeat_roxanne; copy the profile afterwards to resume from there",
    )
    parser.add_argument(
        "--stop-after",
        metavar="OBJECTIVE[,OBJECTIVE]",
        help="end the run once the campaign reports each of these objectives complete (e.g. defeat_roxanne, the end of the first-badge slice)",
    )
    parser.add_argument(
        "--no-battle-animations",
        action="store_true",
        help="turn the game's Battle Scene option off for this run (battles ~30%% shorter; for development, not for streaming)",
    )
    parser.add_argument(
        "--frame-time-log",
        action="store_true",
        help="start the bot with --frame-time-log (every frame over 16.7 ms, with what the bot was doing, to frame_times.jsonl in the profile copy)",
    )
    parser.add_argument("--silent-seconds", type=float, default=180.0)
    parser.add_argument(
        "--trace",
        action="store_true",
        help="start the bot with --trace (high-volume diagnostic records; for diagnostic runs, not routine ones)",
    )
    parser.add_argument("--check-only", help="judge an existing events.jsonl without starting a run")
    args = parser.parse_args(argv)

    if args.check_only:
        events = load_events(Path(args.check_only))
        print(summarize(events))
        broken = evaluate_invariants(events)
        print("INVARIANTS HELD" if not broken else "INVARIANTS BROKEN:\n  " + "\n  ".join(broken))
        return 0 if not broken else 1

    root = supervised_run_root()
    root.mkdir(exist_ok=True)
    profile = copy_profile(args.profile, root)
    event_log = root / f"{profile}.events.jsonl"
    console_log = root / f"{profile}.stdout"
    command, env = build_command(
        profile,
        speed=args.speed,
        headless=not args.window,
        event_log=event_log,
        on_top=args.on_top,
        capture_state_at=args.capture_state_at,
        trace=args.trace,
        battle_animations=not args.no_battle_animations,
        frame_time_log=args.frame_time_log,
        verbose_console=args.verbose_console,
    )
    print(f"profile copy: profiles/{profile}\nevents: {event_log}\nconsole: {console_log}")
    stop_after = frozenset(part.strip() for part in (args.stop_after or "").split(",") if part.strip())
    started = time.monotonic()
    with open(console_log, "w") as stdout:
        process = subprocess.Popen(command, env=env, stdout=stdout, stderr=subprocess.STDOUT)
        reason = None
        try:
            while process.poll() is None:
                time.sleep(5)
                events = load_events(event_log) if event_log.exists() else []
                age = time.time() - (event_log.stat().st_mtime if event_log.exists() else time.time() - 0)
                # A run that has not written its first event yet is given the full silent window from its start.
                age = min(age, time.monotonic() - started)
                reason = should_stop(
                    events,
                    last_write_age=age,
                    silent_seconds=args.silent_seconds,
                    elapsed=time.monotonic() - started,
                    limit_seconds=args.minutes * 60,
                    stop_after=stop_after,
                )
                if reason:
                    process.terminate()
                    try:
                        process.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    break
        except KeyboardInterrupt:
            process.terminate()
            reason = "interrupted"
    events = load_events(event_log) if event_log.exists() else []
    print(f"stopped: {reason or 'process exited'} after {time.monotonic() - started:.0f}s")
    print(summarize(events))
    states = captured_states(profile)
    if states:
        print(
            f"captured state: {states[-1]}\nresume from it with:  cp -R profiles/{profile} profiles/diag_resume_here && "
            f"python3 tools/supervised_run.py --profile diag_resume_here --speed 0 --minutes 30 --window --on-top"
        )
    broken = evaluate_invariants(events)
    print("INVARIANTS HELD" if not broken else "INVARIANTS BROKEN:\n  " + "\n  ".join(broken))
    return 0 if not broken else 1


if __name__ == "__main__":
    raise SystemExit(main())
