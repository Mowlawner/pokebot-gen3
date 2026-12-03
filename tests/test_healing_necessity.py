from modules.nuzlocke.healing_necessity import healing_necessity


def test_nothing_known_requires_nothing():
    assert healing_necessity().necessary is False
    assert healing_necessity(capture_unsafe=None, trainer_floor=None, lowest_hp_ratio=None).necessary is False


def test_a_capture_only_a_healed_member_can_carry_requires_a_heal():
    result = healing_necessity(capture_unsafe=True)
    assert result.necessary and result.reasons == ("capture_needs_a_healed_member",)


def test_a_safe_capture_requires_nothing():
    assert healing_necessity(capture_unsafe=False).necessary is False


def test_a_trainer_floor_above_the_lowest_member_requires_a_heal():
    assert healing_necessity(trainer_ahead=True, trainer_floor=0.6, lowest_hp_ratio=0.29).necessary is True


def test_a_trainer_floor_is_not_a_requirement_without_a_trainer_ahead_or_when_met():
    assert healing_necessity(trainer_ahead=False, trainer_floor=0.6, lowest_hp_ratio=0.29).necessary is False
    assert healing_necessity(trainer_ahead=True, trainer_floor=0.6, lowest_hp_ratio=0.8).necessary is False


def test_reasons_accumulate():
    result = healing_necessity(capture_unsafe=True, trainer_ahead=True, trainer_floor=0.6, lowest_hp_ratio=0.2)
    assert result.reasons == ("capture_needs_a_healed_member", "trainer_needs_more_hp")
    assert "capture" in result.describe()
