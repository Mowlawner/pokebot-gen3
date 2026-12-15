"""Run configuration and extension contracts for campaign rules.

This module is intentionally independent of emulator access, event reduction,
and profile I/O.  Configuration loaders translate their representation into
``CampaignRulesConfig`` at the application boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Protocol, TypeVar, runtime_checkable

from .resource_policy import PokeballRestockPolicy, RecoverySupplyPolicy

if TYPE_CHECKING:
    from .campaign_state import CampaignState


class CampaignRuleId(str, Enum):
    """Stable identifiers suitable for profile/run configuration."""

    ONE_ENCOUNTER_PER_AREA = "one_encounter_per_area"
    FAINTING = "fainting"
    SPECIES_CLAUSE = "species_clause"
    LEVEL_CAP = "level_cap"
    SET_BATTLE_STYLE = "set_battle_style"
    WHITEOUT_FAILURE = "whiteout_failure"


class WurmpleClausePolicy(Enum):
    """How the Species Clause treats Wurmple's two evolution branches."""

    # Wurmple's personality fixes whether it becomes Silcoon or Cascoon. Each branch is its own line: you may own one
    # Silcoon-line and one Cascoon-line Pokémon, but never two Wurmple and never two of the same branch.
    BRANCH = "branch"
    # The standard clause: every Wurmple-family Pokémon shares one slot.
    FAMILY = "family"


class GiftEncounterPolicy(str, Enum):
    """How a Pokémon the player did not catch in a wild encounter (a starter or other gift) interacts with the areas.

    ``EXEMPT``: gifts are never encounters and never use up an area (the original behavior).
    ``MET_LOCATION``: the game's own met location decides: an owned Pokémon that was not a recorded wild catch
    claims the area its met location names, so a wild first encounter there is no longer legal (Route 101,
    where the starter is received, is the usual case).
    """

    EXEMPT = "exempt"
    MET_LOCATION = "met_location"


DEFAULT_NUZLOCKE_RULES = frozenset(
    {
        CampaignRuleId.ONE_ENCOUNTER_PER_AREA,
        CampaignRuleId.FAINTING,
        CampaignRuleId.SPECIES_CLAUSE,
        CampaignRuleId.LEVEL_CAP,
        CampaignRuleId.WHITEOUT_FAILURE,
    }
)


@dataclass(frozen=True, slots=True)
class CampaignRulesConfig:
    """The enabled campaign rules for one run.

    The default is deliberately compatible with the existing Nuzlocke runtime.
    Use :meth:`unrestricted` for a campaign run with no Nuzlocke constraints.
    """

    enabled_rules: frozenset[CampaignRuleId] = DEFAULT_NUZLOCKE_RULES
    pokeball_policy: PokeballRestockPolicy = field(default_factory=PokeballRestockPolicy)
    recovery_supply_policy: RecoverySupplyPolicy = field(default_factory=RecoverySupplyPolicy)
    # Species Clause re-rolls: ``None`` means unlimited (the default).  A number
    # caps how many duplicate species may be skipped in one area; after that the
    # next encounter in the area is accepted as the area's encounter even if it
    # is a duplicate.
    species_clause_max_duplicates_per_area: int | None = None
    gift_encounter_policy: GiftEncounterPolicy = GiftEncounterPolicy.EXEMPT
    # House rule: the whole Safari Zone is one area (its zones share a region-map section). ``False`` makes each zone its own area.
    safari_zone_single_area: bool = True
    # Share of an area's wild table (by encounter rate) the party must be able to carry within the faint bound
    # before a first-encounter capture is attempted; below it the campaign trains first.
    capture_coverage_required_fraction: float = 0.9
    wurmple_clause: WurmpleClausePolicy = WurmpleClausePolicy.BRANCH
    # The capture odds a species needs to count as carried: a number from 0.5 to 0.99, ``"run"`` or ``"encounter"`` (see ``capture_odds_policy``).
    capture_min_odds: float | str = 0.5
    # Whether to fight the rival's optional second battle on Route 22 (FireRed and LeafGreen): ``"always"``, ``"never"`` or ``"random"`` (see ``optional_fight_policy``).
    rival_route22_fight: str = "random"
    # Whether a faint against the first rival (Route 103 in Ruby/Sapphire/Emerald, Oak's Lab in FireRed/LeafGreen) is a death like any other.  ``True`` (the default)
    # counts it, so losing that fight ends the run and the game is reset; ``False`` ignores faints in that one battle (and the whiteout that follows it).
    intro_rival_loss_counts_as_death: bool = True

    def __post_init__(self) -> None:
        """Keep direct callers subject to the same policy validation as config files."""

        if not isinstance(self.pokeball_policy, PokeballRestockPolicy):
            raise ValueError("pokeball_policy must be a PokeballRestockPolicy")
        if not isinstance(self.recovery_supply_policy, RecoverySupplyPolicy):
            raise ValueError("recovery_supply_policy must be a RecoverySupplyPolicy")
        fraction = self.capture_coverage_required_fraction
        if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) or not 0.0 <= float(fraction) <= 1.0:
            raise ValueError("capture_coverage_required_fraction must be a number between 0 and 1")
        if not isinstance(self.gift_encounter_policy, GiftEncounterPolicy):
            raise ValueError("gift_encounter_policy must be a GiftEncounterPolicy")
        if not isinstance(self.wurmple_clause, WurmpleClausePolicy):
            raise ValueError("wurmple_clause must be a WurmpleClausePolicy")
        from modules.capture_odds_policy import validate_setting

        object.__setattr__(self, "capture_min_odds", validate_setting(self.capture_min_odds))
        from .optional_fight_policy import validate_fight_setting

        object.__setattr__(self, "rival_route22_fight", validate_fight_setting(self.rival_route22_fight))
        cap = self.species_clause_max_duplicates_per_area
        if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or cap < 1):
            raise ValueError("species_clause_max_duplicates_per_area must be a positive integer or None")

    @classmethod
    def from_names(
        cls,
        names: tuple[str, ...] | list[str],
        *,
        pokeball_lower_threshold: int = 5,
        pokeball_upper_target: int = 10,
        antidote_lower_threshold: int = 2,
        antidote_target: int = 4,
        potion_lower_threshold: int = 2,
        potion_target: int = 5,
        recovery_cash_floor: int = 200,
        species_clause_max_duplicates_per_area: int | None = None,
        gift_encounter_policy: str | GiftEncounterPolicy = GiftEncounterPolicy.EXEMPT,
        safari_zone_single_area: bool = True,
        capture_coverage_required_fraction: float = 0.9,
        wurmple_clause: str | WurmpleClausePolicy = WurmpleClausePolicy.BRANCH,
        capture_min_odds: float | str = 0.5,
        rival_route22_fight: str = "random",
        intro_rival_loss_counts_as_death: bool = True,
    ) -> "CampaignRulesConfig":
        """Build configuration from serialized rule identifier names."""

        return cls(
            frozenset(CampaignRuleId(name) for name in names),
            PokeballRestockPolicy(pokeball_lower_threshold, pokeball_upper_target),
            RecoverySupplyPolicy(
                antidote_lower_threshold,
                antidote_target,
                potion_lower_threshold,
                potion_target,
                recovery_cash_floor,
            ),
            species_clause_max_duplicates_per_area,
            GiftEncounterPolicy(gift_encounter_policy),
            bool(safari_zone_single_area),
            capture_coverage_required_fraction,
            WurmpleClausePolicy(wurmple_clause),
            capture_min_odds,
            rival_route22_fight,
            bool(intro_rival_loss_counts_as_death),
        )

    @classmethod
    def unrestricted(cls) -> "CampaignRulesConfig":
        """Build configuration with every optional campaign rule disabled."""

        return cls(frozenset())

    def is_enabled(self, rule: CampaignRuleId) -> bool:
        """Return whether the supplied rule is enabled for this run."""

        return rule in self.enabled_rules


RuleConstraint = TypeVar("RuleConstraint")


@runtime_checkable
class CampaignRule(Protocol[RuleConstraint]):
    """Pure extension point for rules that constrain campaign decisions.

    Concrete rules may return any immutable assessment type.  They must not
    read emulator state or mutate objectives; planners apply their returned
    constraints when selecting an objective or battle action.
    """

    rule_id: CampaignRuleId

    def evaluate(self, state: "CampaignState") -> RuleConstraint:
        """Assess the already-materialized campaign state."""

    def constrain(self, state: "CampaignState", candidate: RuleConstraint) -> RuleConstraint:
        """Return a constrained candidate without mutating it."""
