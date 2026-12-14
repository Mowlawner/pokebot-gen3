"""The live glue for the no-overleveling plan, with fake data sources."""

from types import SimpleNamespace

from modules.nuzlocke.training_plan_runtime import plan_capture_training
from modules.nuzlocke.training_schedule import Assignment

BASE = frozenset({"Cascoon", "Poochyena", "Silcoon", "Slakoth", "Wurmple"})
TABLE = [
    SimpleNamespace(species=SimpleNamespace(name=n), encounter_rate=r, min_level=3, max_level=6)
    for n, r in (
        ("Poochyena", 30),
        ("Wurmple", 25),
        ("Shroomish", 15),
        ("Silcoon", 10),
        ("Cascoon", 10),
        ("Taillow", 5),
        ("Slakoth", 5),
    )
]
STEPS = {
    "Mudkip": ((9, BASE), (13, BASE | {"Shroomish", "Taillow"})),
    "Wurmple": ((4, frozenset({"Cascoon", "Silcoon"})), (8, frozenset({"Cascoon", "Silcoon", "Shroomish"}))),
}


def mon(name, level, hp=20):
    species = SimpleNamespace(
        name=name, types=(), level_up_type=SimpleNamespace(get_experience_needed_for_level=lambda lv: lv**3)
    )
    return SimpleNamespace(nickname=name, species=species, level=level, current_hp=hp, total_hp=hp, is_egg=False)


def run(party=None, *, solo_ok=("Wurmple", "Mudkip"), **kwargs):
    party = party or [mon("Mudkip", 9), mon("Wurmple", 4)]
    return plan_capture_training(
        party,
        TABLE,
        trainer_level=kwargs.pop("trainer_level", 9),
        level_cap=kwargs.pop("level_cap", 15),
        required=0.9,
        train_maps=[((0, 17), ["route"])],
        member_steps=lambda member, encounters: STEPS[member.species.name],
        member_at_level=lambda member, level: SimpleNamespace(who=member.species.name),
        health=lambda projected, table: SimpleNamespace(viable_when_healed=projected.who in solo_ok),
        wild_exp=lambda table: 40.0,
        matchup=lambda types, boss: 0.5,
        **kwargs,
    )


def test_it_plans_the_cheap_member_and_leaves_the_sturdy_one_alone():
    outcome = run()
    assert outcome.targets == {"Mudkip": 9, "Wurmple": 8}
    assert outcome.plan.trainees == ("Wurmple",)
    assert outcome.carried_out and not outcome.plan.exceeds_trainer_level
    assert isinstance(outcome.first, Assignment) and outcome.first.trainee == "Wurmple" and outcome.first.independent


def test_a_plan_that_cannot_be_carried_out_is_rejected_for_the_next_best():
    """Wurmple has no safe route anywhere alone, so it cannot be trained by itself; the sturdy member is given the room to host it, and no more.

    With only the coverage steps on offer the sturdy member went to its next step (13). Every level is an option now, so it is planned to the
    smallest room that carries Wurmple to 8 (the plan still passes the next trainer's level, visibly).
    """

    outcome = run(solo_ok=("Mudkip",))
    assert outcome.targets["Wurmple"] == 8
    assert 9 < outcome.targets["Mudkip"] < 13 and outcome.plan.exceeds_trainer_level
    assert outcome.carried_out


def test_the_description_names_targets_the_first_assignment_and_the_time_taken():
    text = run().describe()
    assert "Wurmple->8" in text and "carried_out=True" in text and "computed_in=" in text


def test_no_plan_for_an_empty_party_or_table():
    assert plan_capture_training([], TABLE, trainer_level=9, level_cap=15, required=0.9) is None
    assert plan_capture_training([mon("Mudkip", 9)], [], trainer_level=9, level_cap=15, required=0.9) is None


def test_fainted_members_and_eggs_are_not_planned():
    fainted = mon("Wurmple", 4, hp=0)
    outcome = run([mon("Mudkip", 9), fainted])
    assert outcome is not None and "Wurmple" not in outcome.targets


# --- coverage_steps: a real member's coverage as it levels --------------------------------------------------------


def test_coverage_steps_lists_only_the_levels_where_the_covered_set_changes():
    from unittest.mock import patch

    from modules.nuzlocke import capture_coverage as cc

    encounters = TABLE[:3]
    member = SimpleNamespace(level=4)

    def fake_member_at_level(m, level):
        return SimpleNamespace(level=level)

    def fake_faint(projected, species, wild_level):
        # Poochyena from Lv4, Wurmple from Lv6, Shroomish from Lv8
        needed = {"Poochyena": 4, "Wurmple": 6, "Shroomish": 8}[species.name]
        return (0.0 if projected.level >= needed else 0.5), 1.0

    with patch.object(cc, "_member_at_level", fake_member_at_level), patch.object(cc, "best_capture_faint", fake_faint):
        steps = cc.coverage_steps(member, encounters, span=6)
    assert [(level, sorted(covered)) for level, covered in steps] == [
        (4, ["Poochyena"]),
        (6, ["Poochyena", "Wurmple"]),
        (8, ["Poochyena", "Shroomish", "Wurmple"]),
    ]


def test_coverage_steps_stops_when_the_member_cannot_be_projected():
    from unittest.mock import patch

    from modules.nuzlocke import capture_coverage as cc

    def broken(member, level):
        raise ValueError("no stats")

    with patch.object(cc, "_member_at_level", broken):
        assert cc.coverage_steps(SimpleNamespace(level=4), TABLE[:2]) == ()
