import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from search_domain import (
    ExpansionBatch, HostSearchMailbox, HostSearchProvider, Observation,
    ProviderRegistry, SearchCursor, SearchRequest, SearchSession,
    WebSearchProvider, WebEvidenceExecutor, Option, initialize_search,
)


class HostProviderTests(unittest.TestCase):
    @staticmethod
    def executor(option, goal):
        return Observation(False, [], 0.0)

    def session(self, registry, **kwargs):
        return initialize_search(SearchRequest(
            "metal fracture research", expansion_only=True, max_rounds=100,
            **kwargs,
        ), registry=registry, executor=self.executor)

    def test_native_search_gets_first_calls_and_dominates_supplementary_group(self):
        calls = []

        def search(request):
            calls.append("host-search")
            return {"results": [], "next_token": str(int(request["continuation"] or 0) + 1)}

        registry = ProviderRegistry()
        registry.register_host_search(search)
        for index in range(7):
            pid = f"supplement-{index}"

            def factory(plan, pid=pid):
                def provider(region, cursor, agent, coordinator):
                    calls.append(pid)
                    return ExpansionBatch(cursor=SearchCursor(pid, offset=cursor.offset + 1), progress=True)
                return provider

            registry.register(pid, factory)
        session = self.session(registry, max_expansions=180)
        report = session.run()
        self.assertEqual(calls[:8], ["host-search"] * 8)
        self.assertGreater(calls.count("host-search"), len(calls) * 0.75)
        self.assertTrue(all(pid in calls for pid in registry.ids()))
        self.assertEqual(report.fairness["routes"]["root::host-search"]["configured_weight"], 8)

    def test_host_transport_error_eventually_uses_supplement(self):
        def search(request):
            raise OSError("host tool unavailable")

        fallback_calls = []
        registry = ProviderRegistry()
        registry.register_host_search(search)
        registry.register("supplement", lambda plan: lambda *args: (
            fallback_calls.append(True) or ExpansionBatch(exhausted=True)
        ))
        session = self.session(registry, error_retry_limit=1, max_expansions=10)
        session.run()
        self.assertEqual(len(fallback_calls), 1)
        self.assertEqual(session.coordinator.provider_stats["root::host-search"].pause_reason, "retry_limit")

    def test_zero_yield_native_route_can_pause_and_release_supplement(self):
        registry = ProviderRegistry()
        registry.register_host_search(lambda request: {"results": []})
        calls = []
        registry.register("supplement", lambda plan: lambda *args: (
            calls.append(True) or ExpansionBatch(exhausted=True)
        ))
        session = self.session(registry, max_expansions=10)
        session.run()
        self.assertEqual(calls, [True])
        self.assertTrue(session.coordinator.provider_stats["root::host-search"].exhausted)

    def test_mailbox_handoff_checkpoint_resume_and_deduplicated_discovery(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = ProviderRegistry()
            registry.register_host_search()
            session = self.session(registry, checkpoint_dir=temp,
                                   provider_ids=("host-search",), max_expansions=4)
            report = session.run()
            self.assertEqual(report.stop_reason, "host_search_pending")
            self.assertEqual(session.coordinator.budget.requests_used, 0)
            self.assertEqual(session.coordinator.provider_stats["root::host-search"].attempts, 0)
            request = session.coordinator.pending_host_search
            mailbox = HostSearchMailbox(Path(temp) / "provider_host_search" / "mailbox")
            mailbox.submit(request["request_id"], {"results": [
                {"title": "A real result", "url": "https://example.test/paper?utm_source=search", "snippet": "research"},
                {"title": "Same paper", "url": "https://example.test/paper"},
                {"title": "Not a source", "url": "javascript:bad()"},
            ]})
            resumed = SearchSession.resume(temp, registry=registry, executor=self.executor)
            report = resumed.run()
            self.assertEqual(resumed.coordinator.provider_weights["host-search"], 8)
            self.assertIsNone(resumed.coordinator.pending_host_search)
            self.assertEqual(report.stop_reason, "expansion_routes_exhausted")
            self.assertEqual(resumed.coordinator.budget.requests_used, 1)
            self.assertEqual(len(resumed.ledger.options), 1)
            self.assertEqual(len(resumed.ledger.evidence.hits), 1)
            self.assertEqual(len(resumed.ledger.covered_obligations()), 0)
            self.assertTrue(list((Path(temp) / "provider_host_search" / "batches").glob("*.json")))

    def test_weights_survive_resume_and_can_be_overridden(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = ProviderRegistry()
            registry.register_host_search()
            session = self.session(registry, checkpoint_dir=temp,
                                   provider_weights={"host-search": 12})
            session.run()
            resumed = SearchSession.resume(temp, registry=registry, executor=self.executor,
                                           overrides={"provider_weights": {"host-search": 16}})
            self.assertEqual(resumed.coordinator.provider_weights["host-search"], 16)
            saved = json.loads((Path(temp) / "coordinator.json").read_text())
            saved.pop("provider_weights")
            saved.pop("pending_host_search")
            (Path(temp) / "coordinator.json").write_text(json.dumps(saved))
            old = SearchSession.resume(temp, registry=registry, executor=self.executor)
            self.assertEqual(old.coordinator.provider_weights["host-search"], 12)

    def test_bing_is_not_dispatched_even_with_high_weight(self):
        plan = SimpleNamespace(request=SimpleNamespace(
            statement="test", metadata={"web_search_engine": "bing", "query_variants": ["test"]},
        ))
        bing = WebSearchProvider(plan)
        with patch("search_domain.web_provider.urlopen") as network:
            with self.assertRaisesRegex(RuntimeError, "Bing search is disabled"):
                bing._fetch("test", 0)
            network.assert_not_called()
        registry = ProviderRegistry()
        registry.register("legacy-bing", lambda plan: bing)
        session = self.session(registry, provider_weights={"legacy-bing": 100})
        report = session.run()
        self.assertEqual(session.coordinator.budget.requests_used, 0)
        self.assertEqual(report.stop_reason, "expansion_routes_paused")
        self.assertFalse(report.fairness["routes"]["root::legacy-bing"]["active"])
        self.assertEqual(report.fairness["routes"]["root::legacy-bing"]["allocation_weight"], 0)
        self.assertTrue(report.fairness["routes"]["root::legacy-bing"]["routing_blocked"])

    def test_explicit_bing_opt_in_and_invalid_weights(self):
        plan = SimpleNamespace(request=SimpleNamespace(metadata={
            "web_search_engine": "bing", "allow_bing_search": True,
        }), goal=SimpleNamespace(statement="test"))
        self.assertFalse(WebSearchProvider(plan).routing_blocked)
        for weight in (-1, float("nan"), float("inf"), True):
            with self.subTest(weight=weight), self.assertRaises(ValueError):
                SearchRequest("test", provider_weights={"host-search": weight})

    def test_malformed_host_response_preserves_cursor(self):
        registry = ProviderRegistry()
        registry.register_host_search(lambda request: {"answer": "no structured sources"})
        session = self.session(registry, error_retry_limit=0, max_expansions=2)
        session.run()
        self.assertEqual(session.coordinator.provider_cursors["root::host-search"].offset, 0)
        self.assertEqual(len(session.ledger.options), 0)

    def test_executor_resume_does_not_reset_content_fetch_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            (output / "executions.json").write_text(json.dumps([
                {"success": True, "error": None},
                {"success": False, "error": "fetch_budget_reached"},
            ]))
            executor = WebEvidenceExecutor(output_dir=output, max_fetches=1)
            with patch("search_domain.web_provider.urlopen") as network:
                observation = executor(Option("p", "root", "paper", evidence_refs=["https://example.test/paper"]),
                                       SimpleNamespace(obligations=[]))
            network.assert_not_called()
            self.assertFalse(observation.success)
            self.assertEqual(executor.fetches, 1)


if __name__ == "__main__":
    unittest.main()
