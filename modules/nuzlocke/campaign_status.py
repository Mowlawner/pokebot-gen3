"""Human-readable projection of the semantic campaign state for the GUI."""

from __future__ import annotations

from dataclasses import dataclass

from modules.goals import Goal, SemanticTarget, SemanticTargetKind
from modules.map_data import MapRSE
from modules.nuzlocke.preparation_status import map_display_name


@dataclass(frozen=True, slots=True)
class CampaignStatus:
    """Observational campaign status; it is never consulted by policy."""

    objective: str | None
    target: SemanticTarget | None
    intent: str
    tactical_goal: Goal | None = None
    complete: bool = False
    # Optional plain-language reason for the step (the status panel falls back to ``intent`` when a publisher does not supply one).
    reason: str | None = None

    @classmethod
    def complete_status(cls) -> "CampaignStatus":
        """Create the terminal GUI status for a completed campaign slice."""

        return cls(None, None, "Campaign complete", complete=True)


def _target_text(target: SemanticTarget | None) -> str:
    """Render a semantic target compactly for human-readable status output."""

    if target is None:
        return "NONE"
    if target.kind is SemanticTargetKind.INTERACTION:
        return target.interaction_id or "interaction"
    if target.kind is SemanticTargetKind.LOCATION:
        map_name = map_display_name(target.target_map)
        location = target.location[1] if target.location is not None else None
        return (
            f"map {target.target_map}"
            + (f" ({map_name})" if map_name is not None else "")
            + (f" at {location}" if location is not None else "")
        )
    map_name = next(
        (member.name.replace("_", " ").title() for member in MapRSE if member.value == target.target_map), None
    )
    if map_name is not None and map_name.startswith("Route") and map_name[5:].isdigit():
        map_name = f"Route {map_name[5:]}"
    return f"map {target.target_map}" + (f" ({map_name})" if map_name is not None else "")


def format_campaign_status(status: CampaignStatus | None) -> str:
    """Format the current semantic campaign status for the GUI."""

    if status is None:
        return "Objective: NONE\nTarget: NONE\nIntent: No semantic objective"
    if status.complete:
        return "Campaign: COMPLETE"
    objective = status.objective or "NONE"
    return f"Objective: {objective}\nTarget: {_target_text(status.target)}\nIntent: {status.intent}"


def recovery_status(target: SemanticTarget | None, intent: str) -> CampaignStatus:
    """Return the GUI projection for the currently executing recovery phase.

    Recovery is an execution interruption of the selected campaign objective,
    but it uses the same projection as ordinary campaign work so the GUI can
    show the concrete target and current intent.  The runtime is responsible
    for publishing this only after the corresponding observation boundary.
    """
    return CampaignStatus("Recover Party", target, intent)


# The eight gym badges in Emerald/Ruby order as ``(badge, leader, city)``: display text only, never consulted by policy.
BADGES = (
    ("Stone", "Roxanne", "Rustboro City"),
    ("Knuckle", "Brawly", "Dewford Town"),
    ("Dynamo", "Wattson", "Mauville City"),
    ("Heat", "Flannery", "Lavaridge Town"),
    ("Balance", "Norman", "Petalburg City"),
    ("Feather", "Winona", "Fortree City"),
    ("Mind", "Tate & Liza", "Mossdeep City"),
    ("Rain", "the Sootopolis leader", "Sootopolis City"),
)
PANEL_WIDTH = 50  # characters per line; the GUI window clips anything longer, which is what made the old three-line status unreadable


def _fit(text: str, width: int = PANEL_WIDTH) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def _wrap(text: str, width: int = PANEL_WIDTH, lines: int = 2) -> list[str]:
    """Break ``text`` at word boundaries into at most ``lines`` lines of ``width``; the last line ends in an ellipsis if the text did not fit."""

    words, out, line = str(text).split(), [], ""
    for word in words:
        if len(line) + len(word) + (1 if line else 0) <= width:
            line = f"{line} {word}".strip()
        else:
            out.append(line)
            line = word
    out.append(line)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = _fit(out[-1] + " …", width)
    return [_fit(item, width) for item in out if item]


def next_badge_text(badges_earned: int | None) -> str:
    if badges_earned is None:
        badges_earned = 0
    if badges_earned >= len(BADGES):
        return "All eight badges earned"
    badge, leader, city = BADGES[badges_earned]
    return f"Next badge: {badge} ({leader}, {city})"


def _overworld_reason(status: CampaignStatus, readiness) -> str:
    """Why the bot is doing this step, from facts the controller already holds. Falls back to the controller's own intent, never to a guess."""

    objective = (status.objective or "").casefold()
    state = getattr(getattr(readiness, "status", None), "value", None)
    reason = str(getattr(readiness, "reason", "") or "")
    if "recover" in objective or "heal" in objective:
        return "party is hurt; healing before anything else"
    if state and state != "ready" and ("prepare" in objective or "train" in objective):
        return f"not ready to win yet: {reason}" if reason else "not ready to win yet; getting stronger first"
    if state == "ready" and "prepare" not in objective:
        return "party is ready for this fight"
    if status.reason:
        return status.reason
    # A bare verb says what the bot is doing, not why; say what it means for the step.
    plain = {
        "Navigate": "on the way to the stop below",
        "Interact": "using the stop below",
        "Targetless fallback": "no target yet; looking for one",
    }
    return plain.get(status.intent, status.intent)


def format_status_panel(
    status: CampaignStatus | None,
    *,
    plan=None,
    in_battle: bool = False,
    badges_earned: int | None = None,
    readiness=None,
) -> str:
    """The GUI status: short lines that fit the window.

    Overworld: the next badge, the current step, and why the bot is doing it. In a battle with a plan: the idea, what it is expected to cost, who may be
    lost, and the move being made now.
    """

    if status is not None and status.complete:
        return "Campaign: COMPLETE"
    if in_battle and plan is not None:
        lines = ["Battle plan: " + plan.intent]
        wrapped = _wrap(lines[0], lines=2)
        cost = f"Cost: ~{plan.expected_faints:.1f} faints, ~{plan.turns:.0f} turns" + (
            f", ~{plan.potions:.0f} Potions" if plan.potions >= 0.5 else ""
        )
        out = [*wrapped, _fit(cost)]
        if plan.sacrifice:
            out.append(_fit(f"Expects to lose: {plan.sacrifice}"))
        elif plan.faint_chances:
            who, chance = plan.faint_chances[0]
            out.append(_fit(f"Biggest risk: {who} {chance:.0%}"))
        out.append(_fit(f"Now: {plan.next_label}"))
        return "\n".join(out)
    if status is None:
        return "\n".join([_fit(next_badge_text(badges_earned)), "Step: waiting for a campaign objective"])
    step = status.objective or "no objective"
    target = _target_text(status.target)
    reason = _overworld_reason(status, readiness)
    out = [_fit(next_badge_text(badges_earned)), _fit(f"Step: {step}")]
    out.extend(_wrap(f"Why: {reason}", lines=2))
    if status.target is not None:
        out.append(_fit(f"Going to: {target}"))
    return "\n".join(out)


__all__ = [
    "BADGES",
    "CampaignStatus",
    "format_campaign_status",
    "format_status_panel",
    "next_badge_text",
    "recovery_status",
]
