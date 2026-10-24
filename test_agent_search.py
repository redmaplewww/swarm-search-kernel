import json
import tempfile
import unittest
from pathlib import Path

from agent_search import (
    CandidateBatch,
    DomainComponent,
    EvidenceVerifier,
    Observation,
    Option,
    SearchEngine,
    SearchLedger,
    SearchConfig,
    parse_goal,
    parse_observation,
    parse_option,
    vectorize_goal,
)


class AgentSearchTests(unittest.TestCase):
    def make_goal(self):
        return vectorize_goal(
            "find a reliable answer",
            ["evidence", "validation"],
            {"open_world": True, "bridge_required": True},
            root_component="a",
        )

    def test_goal_vector_and_deduplication(self):
        goal = self.make_goal()
        self.assertEqual(goal.vector()["obligation_count"], 2.0)
        ledger = SearchLedger(goal, [DomainComponent("a", "A")])
        first = Option("a-1", "a", "same route", {"x": 1.0})
        second = Option("a-2", "a", "same   route", {"x": 1.0})
        self.assertTrue(ledger.add_option(first))
        self.assertFalse(ledger.add_option(second))

    def test_unbounded_domain_stops_by_budget(self):
        goal = self.make_goal()
        ledger = SearchLedger(goal, [DomainComponent("a", "A", bounded=False)])

        def generator(component, start, count):
            return CandidateBatch(
                [Option(f"a-{i}", "a", f"candidate {i}", {"i": float(i)}, expected_gain=0.1) for i in range(start, start + count)]
            )

        def executor(option, _goal):
            return Observation(False, [], 0.0, "no result")

        report = SearchEngine(ledger, {"a": generator}, executor, max_steps=4).run()
        self.assertEqual(report["stop_reason"], "budget_exhausted")
        self.assertGreater(report["frontier_remaining"], 0)

    def test_bridge_controls_connectivity(self):
        goal = self.make_goal()
        ledger = SearchLedger(goal, [DomainComponent("a", "A"), DomainComponent("b", "B")])

        def generator(component, start, count):
            # Keep ordinary options unhelpful; the bridge must be executed.
            return CandidateBatch([Option(f"{component.component_id}-{start}", component.component_id, "ordinary", {})])

        def bridges(left, right, _goal):
            return [Option("bridge", left.component_id, "connect", {"bridge": 1}, bridge_to=right.component_id, kind="bridge", expected_gain=2.0)]

        def executor(option, _goal):
            if option.kind == "bridge":
                return Observation(True, ["bridge evidence"], 0.95)
            return Observation(False, [], 0.0)

        report = SearchEngine(
            ledger,
            {"a": generator, "b": generator},
            executor,
            bridge_generator=bridges,
            max_steps=3,
        ).run()
        self.assertEqual(report["unconnected_components"], [])
        self.assertEqual(report["reachable_components"], ["a", "b"])

    def test_evidence_and_checkpoint_round_trip(self):
        goal = self.make_goal()
        ledger = SearchLedger(goal, [DomainComponent("a", "A")])
        option = Option("a-1", "a", "evidence", {})
        ledger.add_option(option)
        ledger.record(option, Observation(True, ["evidence"], 0.9), EvidenceVerifier())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.json"
            ledger.save(path)
            restored = SearchLedger.load(path)
            self.assertEqual(restored.events, ledger.events)
            self.assertEqual(restored.covered_obligations(), ["evidence"])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["goal"]["goal_id"], goal.goal_id)

    def test_checkpoint_round_trip_preserves_observation_options_and_discoveries(self):
        goal = self.make_goal()
        ledger = SearchLedger(goal, [DomainComponent("a", "A")])
        option = Option("a-1", "a", "evidence", {})
        ledger.add_option(option)
        observation = Observation(
            True,
            ["evidence"],
            0.9,
            new_options=[Option("a-2", "a", "follow-up")],
            discoveries=[{"kind": "new_alias", "title": "A alias"}],
        )
        ledger.record(option, observation, EvidenceVerifier())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.json"
            ledger.save(path)
            restored = SearchLedger.load(path)
        self.assertIsInstance(restored.observations["a-1"].new_options[0], Option)
        self.assertEqual(restored.observations["a-1"].discoveries[0]["kind"], "new_alias")

    def test_json_contract_parsers(self):
        goal = parse_goal({
            "goal_id": "g1",
            "statement": "test",
            "obligations": ["fact"],
            "root_component": "a",
        })
        option = parse_option({"option_id": "a-1", "component_id": "a", "title": "inspect", "cost": 1})
        observation = parse_observation({
            "success": True,
            "facts": ["fact"],
            "evidence_strength": 0.9,
            "new_options": [option.__dict__],
            "discoveries": [{"kind": "new_domain", "title": "new area"}],
        })
        self.assertEqual(goal.goal_id, "g1")
        self.assertEqual(observation.new_options[0].option_id, "a-1")
        self.assertEqual(observation.discoveries[0]["kind"], "new_domain")

    def test_json_contract_rejects_string_boolean(self):
        with self.assertRaises(TypeError):
            from search_domain import parse_observation
            parse_observation({"success": "false", "facts": [], "evidence_strength": 0.9})

    def test_contradictory_fact_does_not_cover_obligation(self):
        goal = vectorize_goal("verify", ["pressure is positive"], {}, root_component="a")
        ledger = SearchLedger(goal, [DomainComponent("a", "A")])
        option = Option("a-1", "a", "check")
        ledger.add_option(option)
        event = ledger.record(option, Observation(True, ["pressure is positive: false"], 0.95), EvidenceVerifier())
        self.assertEqual(event["status"], "rejected")
        self.assertEqual(event["coverage"], 0.0)

    def test_config_and_event_sink(self):
        goal = self.make_goal()
        ledger = SearchLedger(goal, [DomainComponent("a", "A")])
        seen = []

        def generator(component, start, count):
            return CandidateBatch([Option(f"{component.component_id}-{start}", component.component_id, "evidence", {})], exhausted=True)

        def executor(_option, _goal):
            return Observation(True, ["evidence validation"], 0.95)

        config = SearchConfig(max_steps=2, exploration=0.1)
        report = SearchEngine(ledger, {"a": generator}, executor, config=config, event_sink=seen.append).run()
        self.assertEqual(report["stop_reason"], "all_obligations_verified")
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["status"], "verified")

    def test_bridge_and_search_options_do_not_share_signature(self):
        search = Option("s", "a", "same", {"x": 1})
        bridge = Option("b", "a", "same", {"x": 1}, kind="bridge", bridge_to="b")
        self.assertNotEqual(search.signature, bridge.signature)

    def test_bridge_requirement_prevents_false_completion(self):
        goal = self.make_goal()
        ledger = SearchLedger(goal, [DomainComponent("a", "A"), DomainComponent("b", "B")])

        def generator(component, start, count):
            return CandidateBatch([Option(f"{component.component_id}-{start}", component.component_id, "evidence", {})])

        def executor(_option, _goal):
            return Observation(True, ["evidence validation"], 0.95)

        report = SearchEngine(ledger, {"a": generator, "b": generator}, executor, max_steps=2).run()
        self.assertNotEqual(report["stop_reason"], "all_obligations_verified")
        self.assertIn("b", report["unconnected_components"])


if __name__ == "__main__":
    unittest.main()
