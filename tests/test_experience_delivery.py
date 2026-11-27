from modules.nuzlocke.experience_delivery import Delivery, DeliveryFacts, choose_delivery


def facts(**kw):
    values = dict(trainee_needs_experience=True, solo_known=True, solo_complete=True, solo_win_probability=0.99,
                  solo_active_faint_probability=0.0, solo_party_wipe_probability=0.0, partner_ready=True)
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


def test_nobody_needing_experience_or_high_stakes_skips():
    assert choose_delivery(facts(trainee_needs_experience=False)).method is Delivery.SKIP
    assert choose_delivery(facts(high_stakes=True)).method is Delivery.SKIP


def test_a_risky_solo_line_with_a_party_wipe_chance_does_not_fight():
    assert choose_delivery(facts(solo_party_wipe_probability=0.05)).method is Delivery.OPENING_SWAP
