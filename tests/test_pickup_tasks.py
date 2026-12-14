"""Free items as campaign tasks: discovery against flags and routes, selection order, and the executor hand-off."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import modules.nuzlocke.campaign_objectives as objectives
import modules.nuzlocke.pickup_tasks as pickup_tasks
import modules.nuzlocke.campaign_reachability as reach
from modules.map_items import load_map_items
from modules.nuzlocke.campaign_execution import CampaignExecutionAdapter, CampaignExecutionStatus
from modules.nuzlocke.campaign_objectives import (
    CampaignObjective,
    CampaignPredicate,
    ObjectiveSelection,
    ObjectiveStatus,
    RouteContext,
    RouteRelation,
    _select_available_campaign_tasks,
)
from modules.nuzlocke.campaign_state import Fact
from modules.nuzlocke.item_pickups import PickupPolicy, PickupVerdict
from modules.scene_battles import EMERALD, SceneReader
import tests.test_nuzlocke_campaign_objectives as base_tests

POTION = next(p for p in load_map_items(EMERALD) if p.map_const == "MAP_ROUTE102" and p.item == "ITEM_POTION")
ELSEWHERE = next(p for p in load_map_items(EMERALD) if p.map_const == "MAP_ROUTE104" and p.kind == "ground")


class Flags(SceneReader):
    def __init__(self, set_flags=()):
        self.set_flags = set(set_flags)

    def flag(self, name):
        return name in self.set_flags

    def var(self, name):
        return 0


def route(detour):
    return lambda state, task, progression, graph=None: RouteContext(
        (0, 9),
        (0, 15),
        task.destination,
        10,
        10 + detour,
        detour,
        RouteRelation.ON_ROUTE if detour == 0 else RouteRelation.DETOUR,
    )


class PickupTaskTests(unittest.TestCase):
    def setUp(self):
        self.helper = base_tests.CampaignObjectiveTests("setUp")
        self.helper.setUp()
        self.addCleanup(self.helper.tearDown)
        facts = replace(self.helper.facts(), pokedex_received=Fact.known(True))
        self.state = self.helper.state(balls=3, campaign_facts=facts)
        self.open_access()

    def open_access(self, status=None):
        patcher = patch.object(
            reach,
            "assess_campaign_reachability",
            lambda *a, **k: SimpleNamespace(status=status or reach.CampaignReachabilityStatus.REACHABLE_NOW),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def discover(self, pickups, flags=(), detour=0, **kw):
        no_table = lambda map_id: ()
        with patch.object(objectives, "measure_route_context", route(detour)):
            return pickup_tasks.discover_pickup_tasks(
                self.state,
                (0, 15),
                None,
                pickups=pickups,
                reader=Flags(flags),
                party=(),
                wild_table=no_table,
                steps_fn=lambda start, map_id, pickup: detour,
                **kw,
            )

    def test_an_available_on_route_pickup_becomes_a_collect_task_with_its_reason(self):
        (task,) = self.discover((POTION,))
        self.assertEqual(task.objective_id, f"collect_item:{POTION.pickup_id}")
        self.assertEqual((task.task_kind, task.destination), ("optional", POTION.map_id))
        self.assertIs(task.pickup_assessment.verdict, PickupVerdict.COLLECT)
        self.assertIn("on the route", task.pickup_assessment.reason)
        self.assertIs(task.pickup, POTION)

    def test_a_taken_pickup_makes_no_task(self):
        self.assertEqual(self.discover((POTION,), flags={POTION.flag}), ())

    def test_a_far_cheap_pickup_is_kept_as_a_deferral_with_the_arithmetic(self):
        (task,) = self.discover((POTION,), detour=900)
        self.assertIs(task.pickup_assessment.verdict, PickupVerdict.DEFER)
        self.assertIn("900-step round trip", task.pickup_assessment.reason)

    def test_a_map_with_no_route_is_counted_not_tasked(self):
        with patch.object(
            objectives,
            "measure_route_context",
            lambda *a, **k: RouteContext((0, 9), (0, 15), (0, 1), None, None, None, RouteRelation.UNREACHABLE),
        ):
            tasks = pickup_tasks.discover_pickup_tasks(
                self.state,
                (0, 15),
                None,
                pickups=(POTION, ELSEWHERE),
                reader=Flags(),
                party=(),
                wild_table=lambda m: (),
            )
        self.assertEqual(tasks, ())
        self.assertEqual(pickup_tasks.unrouted[0], 2)

    def test_selection_takes_a_collectable_pickup_before_required_progression_and_not_a_deferred_one(self):
        required = CampaignObjective(
            "required",
            "required",
            (CampaignPredicate("ready", "ready", lambda _: Fact.known(True)),),
            CampaignPredicate("done", "done", lambda _: Fact.known(False)),
        )
        (collect,) = self.discover((POTION,))
        picked = _select_available_campaign_tasks((required, collect), self.state)
        self.assertEqual(picked.objective.objective_id, collect.objective_id)
        self.assertIn("free item", picked.reason)
        (deferred,) = self.discover((POTION,), detour=900)
        self.assertEqual(
            _select_available_campaign_tasks((required, deferred), self.state).objective.objective_id, "required"
        )

    def test_a_pending_safety_task_outranks_a_pickup(self):
        safety = CampaignObjective(
            "HEAL",
            "heal",
            (CampaignPredicate("r", "r", lambda _: Fact.known(True)),),
            CampaignPredicate("d", "d", lambda _: Fact.known(False)),
            task_kind="safety",
        )
        (collect,) = self.discover((POTION,))
        selected = _select_available_campaign_tasks((safety, collect), self.state).objective
        self.assertNotEqual(selected.objective_id, collect.objective_id)

    def test_the_executor_adapter_mounts_a_collect_task(self):
        (collect,) = self.discover((POTION,))
        result = CampaignExecutionAdapter.translate(ObjectiveSelection(collect, ObjectiveStatus.READY, "x"))
        self.assertIs(result.status, CampaignExecutionStatus.READY)
        self.assertTrue(callable(result.capability))

    def test_an_unjudgeable_pickup_is_reported_not_dropped_silently(self):
        from modules.map_items import Pickup

        unreadable = replace(
            POTION,
            condition_sources=("",) * (len(POTION.conditions) - 1) + ("unknown",),
            conditions=POTION.conditions + (("VAR_RESULT", "!=", "FALSE"),),
        )
        printed = []
        pickup_tasks._UNRESOLVED_REPORTED[0] = None
        with patch.object(pickup_tasks, "print_always", lambda fn: printed.append(fn())):
            self.assertEqual(self.discover((unreadable,)), ())
            self.discover((unreadable,))
        reports = [line for line in printed if "CAMPAIGN_PICKUPS_UNRESOLVED" in line]
        self.assertEqual(len(reports), 1)
        self.assertIn(unreadable.pickup_id, reports[0])
        self.assertIn("script value the scanner does not model", reports[0])

    def test_a_report_names_what_waits_and_why(self):
        (deferred,) = self.discover((POTION,), detour=900)
        printed = []
        pickup_tasks._REPORTED[0] = None
        with patch.object(pickup_tasks, "print_always", lambda fn: printed.append(fn())):
            pickup_tasks.report_pickups((deferred,))
            pickup_tasks.report_pickups((deferred,))
        self.assertEqual(len(printed), 1)
        self.assertIn("CAMPAIGN_PICKUPS_DEFER", printed[0])
        self.assertIn("900-step round trip", printed[0])

    def test_nothing_is_collected_before_the_pokedex_ends_the_opening(self):
        self.state = self.helper.state(balls=3)  # pokedex_received is not known true
        self.assertEqual(self.discover((POTION,)), ())

    def test_a_map_the_campaign_cannot_reach_yet_makes_no_task(self):
        self.open_access(reach.CampaignReachabilityStatus.UNREACHABLE)
        self.assertEqual(self.discover((POTION,)), ())
        self.assertEqual(pickup_tasks.unrouted[0], 1)

    def test_one_failed_pickup_holds_every_pickup_back_until_progress(self):
        blocked = {f"collect_item:{ELSEWHERE.pickup_id}": objectives.campaign_progress_signature(self.state)}
        with patch.object(objectives.context, "campaign_blocked_objectives", blocked, create=True):
            self.assertTrue(objectives._objective_is_blocked(self.state, f"collect_item:{POTION.pickup_id}"))
            self.assertFalse(objectives._objective_is_blocked(self.state, "obtain_encounter:3:20"))

    def test_a_blocked_pickup_is_not_offered_again_until_progress(self):
        blocked = {f"collect_item:{POTION.pickup_id}": objectives.campaign_progress_signature(self.state)}
        with patch.object(objectives.context, "campaign_blocked_objectives", blocked, create=True):
            self.assertEqual(self.discover((POTION,)), ())

    def test_a_corridor_item_behind_an_obstacle_makes_no_task(self):
        """Run 34: Route 2's Ether is on a corridor map, but a Cut tree cuts the player off from its tile."""

        no_table = lambda map_id: ()
        with patch.object(objectives, "measure_route_context", route(0)):
            tasks = pickup_tasks.discover_pickup_tasks(
                self.state,
                (0, 15),
                None,
                pickups=(POTION,),
                reader=Flags(),
                party=(),
                wild_table=no_table,
                steps_fn=lambda *a: None,
            )
        self.assertEqual(tasks, ())
        self.assertEqual(pickup_tasks.unrouted[0], 1)


class RoundTripTests(unittest.TestCase):
    def test_a_round_trip_is_there_plus_back_on_foot_and_unreachable_is_none(self):
        walks = {
            "out": SimpleNamespace(status="reachable", cost=30),
            "back": SimpleNamespace(status="unknown", cost=25),
        }
        graph = SimpleNamespace(
            walking_cost=lambda a, b: walks["out"] if b[1] == (POTION.x, POTION.y) else walks["back"]
        )
        self.assertEqual(pickup_tasks._round_trip_steps(graph, ((0, 9), (3, 3)), POTION.map_id, POTION), 55)
        walks["out"] = SimpleNamespace(status="unreachable", cost=None)
        self.assertIsNone(pickup_tasks._round_trip_steps(graph, ((0, 9), (3, 3)), POTION.map_id, POTION))
        self.assertIsNone(pickup_tasks._round_trip_steps(graph, None, POTION.map_id, POTION))


def test_a_round_trip_waiting_on_the_route_table_defers_instead_of_dropping_the_pickup_silently():
    import pytest

    from modules.nuzlocke.pickup_tasks import _round_trip_steps
    from modules.world_navigation import RouteNotReady, WalkingCost

    class PendingGraph:
        def walking_cost(self, source, target):
            return WalkingCost("pending")

    with pytest.raises(RouteNotReady):
        _round_trip_steps(PendingGraph(), ((0, 1), (1, 1)), (0, 1), SimpleNamespace(x=2, y=2))


class PricedAcrossTransitionTests(unittest.TestCase):
    """Run 164651: at map-transition frames the player's tile is unreadable and every pickup read "no known route"."""

    def setUp(self):
        self.base = PickupTaskTests("setUp")
        self.base.setUp()
        self.addCleanup(self.base.tearDown)
        pickup_tasks._PRICED.clear()
        self.addCleanup(pickup_tasks._PRICED.clear)

    def in_transition(self):
        self.base.state = replace(self.base.state, coordinates=Fact.unknown())

    def test_a_pickup_priced_a_moment_ago_survives_a_frame_with_no_player_tile(self):
        (before,) = self.base.discover((POTION,))
        self.in_transition()
        (during,) = self.base.discover((POTION,))
        self.assertIs(during, before)
        self.assertEqual(pickup_tasks.unrouted[0], 0)

    def test_a_taken_pickup_is_not_kept_across_the_transition(self):
        self.base.discover((POTION,))
        self.in_transition()
        self.assertEqual(self.base.discover((POTION,), flags={POTION.flag}), ())

    def test_a_pickup_never_priced_is_counted_unrouted_while_the_tile_is_unreadable(self):
        self.in_transition()
        self.assertEqual(self.base.discover((POTION,)), ())
        self.assertEqual(pickup_tasks.unrouted[0], 1)


class CutByATrainerTests(unittest.TestCase):
    """Run 181116: a Poke Ball behind Forest trainer 5 must not pull the campaign into that fight."""

    def setUp(self):
        self.base = PickupTaskTests("setUp")
        self.base.setUp()
        self.addCleanup(self.base.tearDown)
        pickup_tasks._PRICED.clear()
        self.addCleanup(pickup_tasks._PRICED.clear)

    def test_a_pickup_on_a_map_where_an_uncleared_trainer_cuts_the_way_is_deferred_with_the_trainer_named(self):
        with patch.object(pickup_tasks, "_cutting_trainers", lambda map_id: ("trainer:(1, 0):5",)):
            (task,) = self.base.discover((POTION,))
        self.assertIs(task.pickup_assessment.verdict, PickupVerdict.DEFER)
        self.assertIn("trainer:(1, 0):5", task.pickup_assessment.reason)
        self.assertIn("does not make that fight", task.pickup_assessment.reason)

    def test_once_the_trainer_is_cleared_the_pickup_is_collectable_again(self):
        with patch.object(pickup_tasks, "_cutting_trainers", lambda map_id: ()):
            (task,) = self.base.discover((POTION,))
        self.assertIs(task.pickup_assessment.verdict, PickupVerdict.COLLECT)

    def test_the_cutting_trainers_come_from_the_route_cut_evidence_minus_the_cleared_ones(self):
        from modules.nuzlocke.scripted_route_evidence import ScriptedRouteEvidence

        evidence = ScriptedRouteEvidence(
            (1, 0), "goal", ("trainer:(1, 0):5", "trainer:(1, 0):6"), ("trainer:(1, 0):5",), travel=True
        )
        with patch("modules.context.context.campaign_scripted_route", evidence, create=True), patch(
            "modules.nuzlocke.resource_runtime._cleared_trainer_ids", lambda: {"trainer:(1, 0):6"}
        ):
            self.assertEqual(pickup_tasks._cutting_trainers((1, 0)), ("trainer:(1, 0):5",))
            self.assertEqual(pickup_tasks._cutting_trainers((3, 0)), ())
