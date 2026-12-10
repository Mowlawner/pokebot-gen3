from modules.nuzlocke.experience_delivery import Delivery, DeliveryFacts, SwapWorth, choose_delivery, swap_worth


def facts(**kw):
    values = dict(
        trainee_needs_experience=True,
        solo_known=True,
        solo_complete=True,
        solo_win_probability=0.99,
        solo_active_faint_probability=0.0,
        solo_party_wipe_probability=0.0,
        partner_ready=True,
        swap=SwapWorth(True, 0.5, 0.1),
    )
    values.update(kw)
    return DeliveryFacts(**values)


def test_a_trainee_that_wins_alone_fights_and_no_swap_is_made():
    assert choose_delivery(facts()).method is Delivery.FIGHT


def test_a_trainee_that_cannot_win_safely_opens_and_swaps_when_a_partner_can_finish():
    assert choose_delivery(facts(solo_win_probability=0.6)).method is Delivery.OPENING_SWAP
    assert choose_delivery(facts(solo_active_faint_probability=0.2)).method is Delivery.OPENING_SWAP


def test_an_unmeasured_or_incomplete_solo_line_is_never_treated_as_safe():
    assert choose_delivery(facts(solo_known=False)).method is Delivery.OPENING_SWAP
    assert choose_delivery(facts(solo_complete=False)).method is Delivery.OPENING_SWAP


def test_no_partner_and_no_safe_solo_line_means_no_experience_move():
    assert choose_delivery(facts(solo_win_probability=0.5, partner_ready=False)).method is Delivery.SKIP


def test_nobody_needing_experience_skips():
    assert choose_delivery(facts(trainee_needs_experience=False)).method is Delivery.SKIP


def test_a_risky_solo_line_with_a_party_wipe_chance_does_not_fight():
    assert choose_delivery(facts(solo_party_wipe_probability=0.05)).method is Delivery.OPENING_SWAP


def test_a_swap_that_is_not_worth_its_exposure_is_skipped():
    choice = choose_delivery(facts(solo_win_probability=0.5, swap=SwapWorth(False, 0.02, 0.2)))
    assert choice.method is Delivery.SKIP and "not worth" in choice.reason


def test_an_unmeasured_swap_never_counts_as_worth_it():
    assert choose_delivery(facts(solo_win_probability=0.5, swap=None)).method is Delivery.SKIP


def test_the_same_swap_is_worth_it_in_an_ordinary_fight_and_not_in_a_boss_fight():
    common = dict(
        share=30.0,
        usable=100.0,
        exposed_faint_probability=0.0,
        exposed_expected_hp_fraction=0.4,
        foe_non_damaging_moves=1,
    )
    assert swap_worth(experience_weight=6.0, **common).worth  # benefit 0.30 vs cost 0.16
    assert not swap_worth(experience_weight=0.5, **common).worth  # benefit 0.025 vs cost 0.16


def test_a_boss_fight_can_still_decide_a_cheap_swap_is_worth_it():
    free = dict(
        share=80.0,
        usable=100.0,
        exposed_faint_probability=0.0,
        exposed_expected_hp_fraction=0.0,
        foe_non_damaging_moves=0,
    )
    assert swap_worth(experience_weight=0.5, **free).worth  # benefit 0.067 vs cost 0


def test_a_member_that_can_use_no_experience_gets_no_benefit():
    assert not swap_worth(
        share=30.0, usable=0.0, experience_weight=6.0, exposed_faint_probability=0.0, exposed_expected_hp_fraction=0.0
    ).worth


def test_a_likely_faint_outweighs_any_benefit():
    assert not swap_worth(
        share=100.0,
        usable=100.0,
        experience_weight=6.0,
        exposed_faint_probability=1.5,
        exposed_expected_hp_fraction=1.0,
    ).worth
