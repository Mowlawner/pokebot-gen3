from types import SimpleNamespace

from modules.modes.campaign import _trainer_risk_selected_for_engagement


def _risk(trainer_id, avoidability, detour=0, confidence="known"):
    return SimpleNamespace(
        trainer_id=trainer_id, avoidability=SimpleNamespace(value=avoidability), detour=detour, confidence=confidence
    )


class _Policy:
    @staticmethod
    def trainer_risk_requires_engagement(risk):
        return risk.avoidability.value in {"unavoidable", "imminent", "practically_unavoidable"}


def _analysis(*risks):
    return SimpleNamespace(trainer_risks=risks)


WOODS = _analysis(
    _risk("devon_goods_researcher", "unavoidable"),
    _risk("trainer:Petalburg Woods (24, 11):10", "unavoidable"),
    _risk("trainer:Petalburg Woods (24, 11):9", "practically_unavoidable"),
)


def test_without_an_exclusion_the_objectives_own_trainer_can_be_the_promoted_risk():
    assert _trainer_risk_selected_for_engagement(WOODS, _Policy) in {
        "devon_goods_researcher",
        "trainer:Petalburg Woods (24, 11):10",
    }


def test_the_objectives_own_trainer_is_excluded_so_a_bystander_is_promoted_first():
    chosen = _trainer_risk_selected_for_engagement(
        WOODS, _Policy, exclude_trainer_ids=frozenset({"devon_goods_researcher"})
    )
    assert chosen == "trainer:Petalburg Woods (24, 11):10"


def test_an_avoidable_bystander_is_never_promoted():
    analysis = _analysis(_risk("devon_goods_researcher", "unavoidable"), _risk("trainer:x", "avoidable"))
    assert (
        _trainer_risk_selected_for_engagement(
            analysis, _Policy, exclude_trainer_ids=frozenset({"devon_goods_researcher"})
        )
        is None
    )


def test_unknown_confidence_risks_are_not_promoted():
    analysis = _analysis(_risk("trainer:x", "unavoidable", confidence="unknown"))
    assert _trainer_risk_selected_for_engagement(analysis, _Policy) is None
