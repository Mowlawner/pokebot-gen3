"""One trainer, two spellings: every store a trainer id crosses layers in must find the same record either way.

Run 11 (goal id never matched the world's static trigger) and run 60 (a decline stored as 'trainer:Route 116 (0, 31):17' and looked up as
'trainer:(0, 31):17', 58 declines in 56 frames) were the same defect. The containers below make the spelling irrelevant; these tests push both
spellings through every cross-layer store.
"""

import inspect
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.goals import EngageTrainer
from modules.trainer_identity import TrainerIdSet, TrainerKeyedDict, canonical_trainer_id, trainer_ids_match

TUPLE = "trainer:(0, 31):17"
NAMED = "trainer:Route 116 (0, 31):17"
OTHER = "trainer:(0, 19):23"


class TestCanonicalId:
    def test_both_spellings_become_the_tuple_spelling(self):
        assert canonical_trainer_id(TUPLE) == TUPLE
        assert canonical_trainer_id(NAMED) == TUPLE
        assert canonical_trainer_id("trainer:Petalburg Woods (24, 11):10") == "trainer:(24, 11):10"

    def test_it_is_idempotent_and_does_not_confuse_trainers(self):
        assert canonical_trainer_id(canonical_trainer_id(NAMED)) == TUPLE
        assert canonical_trainer_id(OTHER) != canonical_trainer_id(TUPLE)
        assert canonical_trainer_id("trainer:(0, 31):18") != TUPLE  # same map, other object

    def test_ids_that_do_not_parse_pass_through(self):
        assert canonical_trainer_id(None) is None
        assert canonical_trainer_id("object:1:Nurse") == "object:1:Nurse"
        assert canonical_trainer_id("fake-id") == "fake-id"

    def test_it_agrees_with_the_matcher(self):
        for left, right in ((TUPLE, NAMED), (TUPLE, OTHER), (NAMED, OTHER)):
            assert (canonical_trainer_id(left) == canonical_trainer_id(right)) == trainer_ids_match(left, right)


class TestContainers:
    def test_a_keyed_dict_finds_a_record_under_either_spelling(self):
        store = TrainerKeyedDict()
        store[NAMED] = 1
        assert store[TUPLE] == 1 and store.get(TUPLE) == 1 and TUPLE in store and NAMED in store
        store[TUPLE] = 2
        assert len(store) == 1 and store[NAMED] == 2
        assert OTHER not in store and store.get(OTHER, "none") == "none"

    def test_a_keyed_dict_built_from_a_mapping_and_its_other_methods(self):
        store = TrainerKeyedDict({NAMED: "a", OTHER: "b"})
        assert store.pop(TUPLE) == "a" and TUPLE not in store
        assert store.setdefault(NAMED, "c") == "c" and store[TUPLE] == "c"
        del store[NAMED]
        assert list(store) == [canonical_trainer_id(OTHER)]

    def test_non_string_keys_are_untouched(self):
        store = TrainerKeyedDict({("map", 1): "x"})
        assert store[("map", 1)] == "x"

    def test_an_id_set_finds_a_member_under_either_spelling(self):
        ids = TrainerIdSet([NAMED])
        assert TUPLE in ids and NAMED in ids and OTHER not in ids
        ids.add(TUPLE)
        assert len(ids) == 1
        ids.discard(NAMED)
        assert not ids


def test_an_engage_goal_is_the_same_goal_whichever_layer_built_it():
    assert EngageTrainer(NAMED) == EngageTrainer(TUPLE)
    assert hash(EngageTrainer(NAMED)) == hash(EngageTrainer(TUPLE))
    assert EngageTrainer(NAMED).trainer_id == TUPLE


class TestCrossLayerStores:
    def test_the_declined_engagement_store(self):
        from modules.nuzlocke import campaign_controller as cc

        signature = [("Mudkip", 12, 37)]
        cc._declined_trainer_engagements.clear()
        with patch.object(cc, "_preparation_party_signature", side_effect=lambda: tuple(signature)):
            cc.decline_trainer_engagement(NAMED, signature)
            assert cc.trainer_engagement_declined(TUPLE) and cc.trainer_engagement_declined(NAMED)
            assert not cc.trainer_engagement_declined(OTHER)
        cc._declined_trainer_engagements.clear()

    def test_the_preparation_trainer_guard_excludes_a_trainer_under_either_spelling(self):
        from modules.nuzlocke import resource_runtime as rr

        guard = rr._TrainerProgressGuard()
        goal = SimpleNamespace(target=EngageTrainer(NAMED))
        for _ in range(guard.LIMIT):
            with patch.object(rr._TrainerProgressGuard, "signature", staticmethod(lambda: ("same",))):
                guard.record(goal, ("same",))
        assert TUPLE in guard.excluded and NAMED in guard.excluded
        assert canonical_trainer_id(NAMED) in frozenset(guard.excluded)  # a frozenset copy keeps the canonical members

    def test_the_controller_keeps_staging_memory_in_a_keyed_dict(self):
        from modules.nuzlocke import campaign_controller as cc

        assert "TrainerKeyedDict" in inspect.getsource(cc.CampaignController.__init__)

    def test_checkpoint_lookup_by_id_accepts_either_spelling(self):
        from modules import trainer_checkpoints as tc

        checkpoint = SimpleNamespace(trainer_affordance_id=NAMED)
        with patch.object(tc, "KNOWN_TRAINER_CHECKPOINTS", (checkpoint,)):
            assert tc.trainer_checkpoint_for_id(TUPLE) is checkpoint
            assert tc.trainer_checkpoint_for_id(NAMED) is checkpoint
            assert tc.trainer_checkpoint_for_id(OTHER) is None
