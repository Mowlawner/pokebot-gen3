"""Pure Emerald level-cap assessment and campaign battle-entry gateway."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, TYPE_CHECKING

from .campaign_state import CampaignFacts, FactStatus
from . import game_data
from .emerald_campaign_registry import EmeraldBossDefinition
from .rule_config import CampaignRuleId
from .rule_config import CampaignRulesConfig

if TYPE_CHECKING:
    from .campaign_state import CampaignState


@dataclass(frozen=True, slots=True)
class LevelCapAssessment:
    """Observed legality result for the active Emerald boss level cap."""

    rule_id: CampaignRuleId
    status: FactStatus
    active_boss: EmeraldBossDefinition | None
    level_cap: int | None
    illegal_party_indices: tuple[int, ...] = ()
    reason: str = ""

    @property
    def legal(self) -> bool:
        """Return whether the assessment is known and has no illegal members."""

        return self.status is FactStatus.KNOWN and not self.illegal_party_indices


def assess_level_cap(
    facts: CampaignFacts,
    party: Iterable[object] | None,
    *,
    objective_id: str | None = None,
) -> LevelCapAssessment:
    """Assess only the active leader objective; never infer a cap from levels."""
    progression = game_data.active_boss(facts)
    if progression.status is not FactStatus.KNOWN:
        return LevelCapAssessment(
            CampaignRuleId.LEVEL_CAP, progression.status, None, None, reason="boss completion is unavailable"
        )
    boss = progression.active_boss
    if boss is None:
        return LevelCapAssessment(CampaignRuleId.LEVEL_CAP, FactStatus.KNOWN, boss, boss.level_cap if boss else None)
    if party is None:
        return LevelCapAssessment(
            CampaignRuleId.LEVEL_CAP, FactStatus.UNKNOWN, boss, boss.level_cap, reason="party is unavailable"
        )
    illegal: list[int] = []
    for index, pokemon in enumerate(party):
        level = getattr(pokemon, "level", None)
        if not isinstance(level, int):
            return LevelCapAssessment(
                CampaignRuleId.LEVEL_CAP, FactStatus.UNKNOWN, boss, boss.level_cap, reason="party level is unavailable"
            )
        if level > boss.level_cap:
            illegal.append(getattr(pokemon, "party_index", index))
    return LevelCapAssessment(
        CampaignRuleId.LEVEL_CAP,
        FactStatus.KNOWN,
        boss,
        boss.level_cap,
        tuple(illegal),
        "party exceeds active leader cap" if illegal else "party is within active leader cap",
    )


def can_receive_experience_without_exceeding_cap(
    pokemon: object,
    experience_gain: int,
    level_cap: int,
) -> bool:
    """Return whether a known Pokémon can receive EXP and remain cap-legal.

    The live party exposes both total EXP and the species growth formula.  A
    current-level check alone is insufficient: a level-14 Pokémon can already
    be close enough to level 16 that one encounter would make it illegal for a
    level-15 leader.  Unknown EXP facts fail closed because this helper is used
    only to authorize an optional training participant.
    """

    if experience_gain < 0 or level_cap < 1:
        return False
    try:
        level = pokemon.level
        total_exp = pokemon.total_exp
        growth = pokemon.species.level_up_type
        if not isinstance(level, int) or not isinstance(total_exp, int):
            return False
        if level > level_cap:
            return False
        if level_cap >= 100:
            return True
        next_cap_exp = growth.get_experience_needed_for_level(level_cap + 1)
        return total_exp + experience_gain < next_cap_exp
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def experience_remaining_in_cap(pokemon: object, level_cap: int) -> int | None:
    """Return how much EXP this Pokémon can still receive below ``level_cap``.

    The campaign rule forbids reaching level ``level_cap + 1``. The returned
    value is therefore the largest integer award that keeps total EXP strictly
    below that next-level threshold. ``None`` means the growth, EXP, or cap
    facts were unavailable, or that level 100 has no finite next threshold.
    """

    if level_cap < 1:
        return None
    try:
        total_exp = pokemon.total_exp
        growth = pokemon.species.level_up_type
        if not isinstance(total_exp, int) or level_cap >= 100:
            return None
        next_cap_exp = growth.get_experience_needed_for_level(level_cap + 1)
        if not isinstance(next_cap_exp, int):
            return None
        return max(0, next_cap_exp - total_exp - 1)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None


class LevelCapRule:
    """Campaign-rule adapter for cap assessment."""

    rule_id = CampaignRuleId.LEVEL_CAP

    def evaluate(self, state: "CampaignState") -> LevelCapAssessment:
        """Assess the current party against the active boss cap."""

        return assess_level_cap(state.campaign_facts, state.party.value if state.party.is_known else None)

    def constrain(self, state: "CampaignState", candidate):
        """Leave non-battle campaign candidates unchanged."""

        return candidate


@dataclass(frozen=True, slots=True)
class BattleEntryDecision:
    """Allow/deny result for entering a campaign battle.

    ``benched_party_indices`` names the members above the cap: they do not deny entry (owner, 2026-11-30) but must not be used; see
    ``modules/nuzlocke/benching.py``.
    """

    allowed: bool
    reason: str
    assessment: LevelCapAssessment
    benched_party_indices: tuple[int, ...] = ()


def evaluate_battle_entry(
    facts: CampaignFacts,
    party: Iterable[object] | None,
    *,
    objective_id: str | None,
    rule_config: CampaignRulesConfig | None = None,
) -> BattleEntryDecision:
    """Single conservative gate used immediately before campaign battle action."""
    if rule_config is not None and not rule_config.is_enabled(CampaignRuleId.LEVEL_CAP):
        assessment = LevelCapAssessment(
            CampaignRuleId.LEVEL_CAP, FactStatus.KNOWN, None, None, reason="level-cap rule disabled"
        )
        return BattleEntryDecision(True, assessment.reason, assessment)
    assessment = assess_level_cap(facts, party, objective_id=objective_id)
    if assessment.status is not FactStatus.KNOWN:
        return BattleEntryDecision(False, f"level-cap legality is {assessment.status.value}", assessment)
    if assessment.illegal_party_indices:
        # Members above the cap are benched, not a violation: the planners keep them out of the fight and the PC routine boxes them. Whether
        # anyone usable is left (a boss with nobody under the cap loses the run) is decided where the party and the dead record are known.
        return BattleEntryDecision(
            True,
            f"{len(assessment.illegal_party_indices)} member(s) above the cap are benched",
            assessment,
            tuple(assessment.illegal_party_indices),
        )
    return BattleEntryDecision(True, assessment.reason or "no active level-cap constraint", assessment)


# A party counts as "at the cap" when every living member is within this many levels of it (owner, 2026-11-24: "if the party is all close to the
# cap it is time to initiate the fight"). Waiting for the last member to reach the cap itself only stalls, because a member one level short
# cannot be trained safely without risking the cap.
NEAR_CAP_MARGIN = 1


def party_near_level_cap(party, level_cap: int | None, margin: int = NEAR_CAP_MARGIN) -> bool:
    """Whether every living, non-egg member is within ``margin`` levels of ``level_cap`` (``False`` for no cap, no living member, or an unreadable level)."""

    if level_cap is None:
        return False
    levels = []
    for pokemon in party or ():
        if (
            getattr(pokemon, "is_egg", False)
            or getattr(pokemon, "egg", False)
            or getattr(pokemon, "current_hp", 1) <= 0
        ):
            continue
        level = getattr(pokemon, "level", None)
        if not isinstance(level, int):
            return False
        levels.append(level)
    return bool(levels) and all(level >= int(level_cap) - int(margin) for level in levels)


def next_boss_level_cap(facts: CampaignFacts) -> int | None:
    """The level cap of the boss registered after the active one, or ``None`` (no next boss registered, or the active boss is unknown).

    While the cap-setting boss is being fought its own cap constrains nothing; experience is then judged against the next boss's cap.
    """

    progression = game_data.active_boss(facts)
    if progression.status is not FactStatus.KNOWN or progression.active_boss is None:
        return None
    bosses = list(game_data.bosses())
    try:
        position = bosses.index(progression.active_boss)
    except ValueError:
        return None
    following = bosses[position + 1] if position + 1 < len(bosses) else None
    return following.level_cap if following is not None else None
