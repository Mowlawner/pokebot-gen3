from types import SimpleNamespace

from modules.nuzlocke.exp_management_safety import experience_management_is_safe


def readiness(value):
    return SimpleNamespace(status=SimpleNamespace(value=value))


def test_outside_a_mandatory_battle_the_experience_policy_is_untouched():
    assert experience_management_is_safe(None, None)
    assert experience_management_is_safe(None, readiness("prepare"))


def test_a_mandatory_battle_with_a_ready_line_may_manage_experience():
    assert experience_management_is_safe("defeat_roxanne", readiness("ready"))


def test_a_mandatory_battle_without_a_ready_line_is_fought_for_the_win():
    assert not experience_management_is_safe("defeat_roxanne", readiness("prepare"))
    assert not experience_management_is_safe("defeat_roxanne", readiness("unknown"))


def test_a_mandatory_battle_with_no_assessment_counts_as_unknown():
    assert not experience_management_is_safe("defeat_roxanne", None)
