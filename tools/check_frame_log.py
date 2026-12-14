"""Judge a frame-time log (``--frame-time-log`` / ``tools/frame_profile_run.py``) against a frame budget.

Usage: python tools/check_frame_log.py LOG.jsonl [--max-ms 1500] [--max-over-100ms 200] [--max-over-budget-share 0.5] [--until-frame N]

Exit status 0 when every limit holds. The defaults are deliberately loose (the state of the bot before the 2026-12-09 audit fixes was a 9 s worst
frame and ~700 frames over 100 ms in a FireRed run to the gym); tighten them on the command line as mechanisms land. Prints the worst frames with their
sampled stack so a failure says where to look.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def load(path: Path) -> tuple[list[dict], list[dict]]:
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    return [r for r in rows if r.get("kind") == "SLOW_FRAME"], [r for r in rows if r.get("kind") == "SUMMARY"]


def judge(
    slow: list[dict], summaries: list[dict], *, max_ms: float, max_over_100: int, max_over_budget_share: float
) -> list[str]:
    problems = []
    frames = sum(s["frames"] for s in summaries)
    worst = max((r["total_ms"] for r in slow), default=0.0)
    over_100 = sum(1 for r in slow if r["total_ms"] > 100)
    share = len(slow) / frames * 100 if frames else 0.0
    if worst > max_ms:
        problems.append(f"worst frame {worst:.0f} ms exceeds {max_ms:.0f} ms")
    if over_100 > max_over_100:
        problems.append(f"{over_100} frames over 100 ms exceeds {max_over_100}")
    if share > max_over_budget_share:
        problems.append(f"{share:.2f}% of frames over the threshold exceeds {max_over_budget_share}%")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("log")
    parser.add_argument("--max-ms", type=float, default=10_000.0)
    parser.add_argument("--max-over-100ms", type=int, default=500)
    parser.add_argument(
        "--max-over-budget-share", type=float, default=1.0, help="percent of frames allowed over the threshold"
    )
    parser.add_argument(
        "--until-frame", type=int, help="ignore frames at or after this application frame (e.g. the slice end)"
    )
    args = parser.parse_args(argv)
    slow, summaries = load(Path(args.log))
    if args.until_frame is not None:
        slow = [r for r in slow if r["app_frame"] < args.until_frame]
        summaries = [s for s in summaries if s["app_frame"] <= args.until_frame]
    frames = sum(s["frames"] for s in summaries)
    print(
        f"{frames} frames, {len(slow)} over the threshold, worst {max((r['total_ms'] for r in slow), default=0):.0f} ms"
    )
    for row in sorted(slow, key=lambda r: -r["total_ms"])[:5]:
        stack = row["stacks"][0]["stack"][:140] if row.get("stacks") else "-"
        print(f"  {row['total_ms']:8.0f} ms frame {row['app_frame']} {row.get('map')} {stack}")
    problems = judge(
        slow,
        summaries,
        max_ms=args.max_ms,
        max_over_100=args.max_over_100ms,
        max_over_budget_share=args.max_over_budget_share,
    )
    print("FRAME BUDGET HELD" if not problems else "FRAME BUDGET BROKEN:\n  " + "\n  ".join(problems))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
