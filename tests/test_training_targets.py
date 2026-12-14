from types import SimpleNamespace

from modules.nuzlocke.training_targets import blocked_party_indices, desired_trainee_index, plan_complete


def mon(name, level, hp=20, egg=False):
    return SimpleNamespace(name=name, level=level, current_hp=hp, is_egg=egg)


identity_of = lambda pokemon: pokemon.name  # noqa: E731
viable = lambda names: (
    lambda pokemon, encounters: SimpleNamespace(viable_when_healed=pokemon.name in names)
)  # noqa: E731


def test_a_planned_member_at_or_above_its_target_is_blocked_from_optional_participation():
    party = [mon("Mudkip", 9), mon("Wurmple", 6), mon("Poochyena", 12), mon("Wingull", 4)]
    targets = {"Mudkip": 9, "Wurmple": 8, "Poochyena": 10}  # Wingull is not part of the plan
    assert blocked_party_indices(party, targets, identity_of=identity_of) == (0, 2)


def test_nothing_is_blocked_without_targets_and_eggs_and_unreadable_members_are_skipped():
    party = [mon("Mudkip", 9)]
    assert blocked_party_indices(party, {}, identity_of=identity_of) == ()
    assert blocked_party_indices([mon("Mudkip", 9, egg=True)], {"Mudkip": 9}, identity_of=identity_of) == ()

    def broken(pokemon):
        raise ValueError("unreadable")

    assert blocked_party_indices(party, {"Mudkip": 9}, identity_of=broken) == ()


def test_the_trainee_with_the_largest_deficit_that_can_fight_here_alone_leads():
    party = [mon("Mudkip", 9), mon("Wurmple", 4), mon("Poochyena", 2), mon("Wingull", 4)]
    targets = {"Mudkip": 9, "Wurmple": 8, "Poochyena": 10}
    assert (
        desired_trainee_index(party, targets, [], identity_of=identity_of, health=viable({"Wurmple", "Poochyena"})) == 2
    )
    # Poochyena (deficit 8) cannot fight this map alone, so the next-largest viable deficit (Wurmple, 4) leads
    assert desired_trainee_index(party, targets, [], identity_of=identity_of, health=viable({"Wurmple"})) == 1


def test_nobody_leads_when_every_planned_member_is_at_target_or_none_is_safe_here():
    party = [mon("Mudkip", 9), mon("Wurmple", 8)]
    assert (
        desired_trainee_index(
            party, {"Mudkip": 9, "Wurmple": 8}, [], identity_of=identity_of, health=viable({"Mudkip", "Wurmple"})
        )
        is None
    )
    assert desired_trainee_index(party, {"Wurmple": 10}, [], identity_of=identity_of, health=viable(set())) is None


def test_a_fainted_trainee_is_never_chosen():
    party = [mon("Wurmple", 4, hp=0), mon("Poochyena", 2)]
    assert (
        desired_trainee_index(
            party, {"Wurmple": 8, "Poochyena": 9}, [], identity_of=identity_of, health=viable({"Wurmple", "Poochyena"})
        )
        == 1
    )


def test_the_plan_is_complete_only_when_every_living_planned_member_reached_its_target():
    targets = {"Mudkip": 9, "Wurmple": 8}
    assert not plan_complete([mon("Mudkip", 9), mon("Wurmple", 7)], targets, identity_of=identity_of)
    assert plan_complete([mon("Mudkip", 9), mon("Wurmple", 8)], targets, identity_of=identity_of)
    assert plan_complete(
        [mon("Mudkip", 10), mon("Wurmple", 8), mon("Wingull", 3)], targets, identity_of=identity_of
    )  # unplanned members do not count
    assert plan_complete(
        [mon("Mudkip", 9), mon("Wurmple", 3, hp=0)], targets, identity_of=identity_of
    )  # the dead are not waited for
    assert not plan_complete([mon("Wingull", 3)], targets, identity_of=identity_of)  # nobody planned is alive


# --- the assisted lead: nobody can train alone, so the lowest-level member that can take a hit leads and the rotation chain runs ----


def test_an_assisted_member_leads_only_when_nobody_can_train_alone():
    party = [mon("Mudkip", 9), mon("Wurmple", 4), mon("Poochyena", 2)]
    targets = {"Mudkip": 9, "Wurmple": 8, "Poochyena": 10}
    nobody_alone = viable(set())
    # independent trainees win whenever one exists
    assert (
        desired_trainee_index(
            party, targets, [], identity_of=identity_of, health=viable({"Wurmple"}), assisted=lambda p, i: True
        )
        == 1
    )
    # none can train alone: the assisted rule decides, and the largest deficit wins among the members it allows
    assert (
        desired_trainee_index(
            party, targets, [], identity_of=identity_of, health=nobody_alone, assisted=lambda p, i: True
        )
        == 2
    )
    assert (
        desired_trainee_index(
            party, targets, [], identity_of=identity_of, health=nobody_alone, assisted=lambda p, i: i == 1
        )
        == 1
    )
    # ... and nobody leads when none is allowed, or when no assisted rule is given (the old behavior)
    assert (
        desired_trainee_index(
            party, targets, [], identity_of=identity_of, health=nobody_alone, assisted=lambda p, i: False
        )
        is None
    )
    assert desired_trainee_index(party, targets, [], identity_of=identity_of, health=nobody_alone) is None


def test_an_assisted_lead_is_never_a_member_at_its_target_or_a_fainted_one():
    party = [mon("Mudkip", 9), mon("Wurmple", 8), mon("Poochyena", 2, hp=0)]
    targets = {"Mudkip": 9, "Wurmple": 8, "Poochyena": 10}
    assert (
        desired_trainee_index(
            party, targets, [], identity_of=identity_of, health=viable(set()), assisted=lambda p, i: True
        )
        is None
    )
