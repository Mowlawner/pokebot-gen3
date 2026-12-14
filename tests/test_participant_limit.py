"""The participant count for one foe, from the harm of each extra switch-in (see ``participant_limit``).

Worked numbers, foe attack 2 HP, finisher 30 HP, sturdy bench 30 HP each: a joiner's entry hit is 2/30. Against the finisher's own entry hit plus
a fight of T of the foe's attacks, harm(n) = (T + 1 + (n - 2)) * 2/30 and delivered(n) = 1 - 1/n when the finisher's share is wasted, so the
chain grows only when T is large enough: T = 2 stays at 2 participants (ties keep the smaller), T = 6 gives 3, T = 10 gives 4.
"""

from modules.nuzlocke.participant_limit import FoeFacts, MemberFacts, entry_harm, plan_participants

FINISHER = MemberFacts("Treecko", 30)
STURDY_BENCH = (MemberFacts("Lori", 30), MemberFacts("Robert", 30), MemberFacts("Dale", 30))
FRAIL_BENCH = (MemberFacts("Lori", 15), MemberFacts("Robert", 15), MemberFacts("Dale", 15))


def foe(turns, damage=2.0, damage_max=3, status=0.0):
    return FoeFacts(damage_expected=damage, damage_max=damage_max, status_chance=status, turns_to_ko=turns)


def test_a_finisher_with_room_never_needs_a_chain():
    plan = plan_participants(foe(10), FINISHER, STURDY_BENCH, leak=0.0)
    assert plan.participants == 2 and plan.chain == ()


def test_the_chain_grows_with_the_length_of_the_fight_when_the_finishers_share_is_wasted():
    assert plan_participants(foe(2), FINISHER, STURDY_BENCH, leak=1.0).participants == 2
    assert plan_participants(foe(6), FINISHER, STURDY_BENCH, leak=1.0).participants == 3
    assert plan_participants(foe(10), FINISHER, STURDY_BENCH, leak=1.0).participants == 4


def test_a_bench_weaker_than_the_finisher_keeps_the_chain_short():
    """Their entry hit is a bigger share of their HP, so it costs about a whole short fight: two participants. A long fight makes it relatively cheap."""

    assert plan_participants(foe(2), FINISHER, FRAIL_BENCH, leak=1.0).participants == 2
    assert plan_participants(foe(6), FINISHER, FRAIL_BENCH, leak=1.0).participants == 3


def test_a_heavy_hitter_keeps_the_chain_at_the_minimum():
    assert plan_participants(foe(2, damage=8.0, damage_max=12), FINISHER, FRAIL_BENCH, leak=1.0).participants == 2


def test_a_partly_wasted_share_is_worth_less_than_a_fully_wasted_one():
    full = plan_participants(foe(10), FINISHER, STURDY_BENCH, leak=1.0).participants
    partial = plan_participants(foe(10), FINISHER, STURDY_BENCH, leak=0.2).participants
    assert partial <= full


def test_a_status_adds_to_every_entry_hit():
    plain = MemberFacts("Lori", 30)
    assert entry_harm(foe(2, status=0.3), plain) > entry_harm(foe(2), plain) + 0.29


def test_a_member_whose_worst_case_is_a_faint_never_joins():
    frail = MemberFacts("Frail", 3)  # the foe's worst hit (3) takes all of it
    plan = plan_participants(foe(10), FINISHER, (frail,), leak=1.0)
    assert plan.participants == 2 and "Frail" not in plan.chain
    assert entry_harm(foe(10), frail) is None


def test_the_cheapest_entry_joins_first_and_faint_risk_is_priced():
    steady = MemberFacts("Steady", 30, faint_probability=0.0)
    shaky = MemberFacts("Shaky", 30, faint_probability=0.04)
    assert entry_harm(foe(2), shaky) > entry_harm(foe(2), steady)
    plan = plan_participants(foe(10), FINISHER, (shaky, steady), leak=1.0)
    assert plan.participants >= 3 and plan.chain[0] == "Steady"


def test_the_chain_never_exceeds_the_candidates_or_the_cap():
    assert plan_participants(foe(20), FINISHER, (MemberFacts("Lori", 30),), leak=1.0).participants <= 3
    assert plan_participants(foe(20), FINISHER, STURDY_BENCH, leak=1.0, max_participants=3).participants <= 3


def test_a_finisher_that_cannot_take_the_entry_hit_keeps_to_the_minimum():
    plan = plan_participants(foe(10, damage=8.0, damage_max=12), MemberFacts("Tiny", 5), STURDY_BENCH, leak=1.0)
    assert plan.participants == 2 and plan.harm == float("inf")


def test_a_leak_outside_zero_to_one_is_clamped():
    assert plan_participants(foe(10), FINISHER, STURDY_BENCH, leak=-3).participants == 2
    assert (
        plan_participants(foe(10), FINISHER, STURDY_BENCH, leak=7).participants
        == plan_participants(foe(10), FINISHER, STURDY_BENCH, leak=1.0).participants
    )


def test_a_joiner_above_the_entry_faint_bound_is_refused_and_a_small_risk_is_priced_in():
    shaky = MemberFacts("Shaky", 30, faint_probability=0.08)
    assert (
        plan_participants(foe(20), FINISHER, (shaky,), leak=1.0).participants == 2
    )  # over the bound: refused outright
    # Raising the bound does not admit it: a faint is priced at ten whole HP bars, so 8% is dearer than the chain saves.
    assert plan_participants(foe(20), FINISHER, (shaky,), leak=1.0, max_entry_faint=0.1).participants == 2
    careful = MemberFacts("Careful", 30, faint_probability=0.02)
    assert plan_participants(foe(20), FINISHER, (careful,), leak=1.0).participants == 3


def test_the_schedule_simulation_honours_a_routes_participant_count():
    from modules.nuzlocke.training_schedule import TrainRoute, simulate

    def run(participants):
        levels = {"Carry": 10, "A": 3, "B": 3, "C": 3}
        targets = {"Carry": 20, "A": 8, "B": 8, "C": 8}

        def routes_at(name, current):
            if name == "Carry":
                return [TrainRoute("m", True, (), 50.0)]
            return [TrainRoute("m", False, ("Carry",), 50.0, chain=("A", "B", "C"), participants=participants)]

        return simulate(levels, targets, routes_at, lambda name, level: level**3)

    two, four = run(2), run(4)
    assert two.reached and four.reached
    # More participants per foe spread the reward over more members, so the same targets are reached in fewer fights for the bench and more of
    # the reward lands on the members that need it: with a chain of four the carry's share per foe is a quarter instead of a half.
    assert four.levels["Carry"] <= two.levels["Carry"]


def test_members_already_switched_in_count_as_participants_without_adding_harm():
    # Two chain members are already in against this foe: with one more candidate the chain can reach four participants in total.
    plan = plan_participants(foe(10), FINISHER, (MemberFacts("Dale", 30),), leak=1.0, already_in=1)
    assert plan.participants == 4 and plan.chain == ("Dale",)
    # With a short fight the same candidate is not worth adding: the count stays at what is already in plus the finisher.
    short = plan_participants(foe(2), FINISHER, (MemberFacts("Dale", 30),), leak=1.0, already_in=1)
    assert short.participants == 3 and short.chain == ()
