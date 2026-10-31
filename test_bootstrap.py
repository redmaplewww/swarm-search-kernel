import json
import tempfile
import unittest
from pathlib import Path

from search_domain import (
    ExpansionBatch,
    DomainComponent,
    Observation,
    Option,
    ProviderRegistry,
    SearchInitializationError,
    SearchRequest,
    SearchBootstrapper,
    SearchCursor,
    initialize_search,
)


class BootstrapTests(unittest.TestCase):
    def _registry(self):
        registry = ProviderRegistry()

        def factory(plan):
            def provider(region, cursor, agent, coordinator):
                if cursor.offset:
                    return ExpansionBatch(cursor=cursor, exhausted=True)
                option = Option("candidate-1", region.region_id, "candidate")
                return ExpansionBatch(
                    options=[option], cursor=SearchCursor("fake", "once", 1),
                    exhausted=True, examined=1, matched=1,
                )

            return provider

        registry.register("fake", factory, capabilities=("evidence",))
        return registry

    @staticmethod
    def _executor(option, goal):
        return Observation(
            True,
            facts=list(goal.obligations),
            evidence_strength=0.95,
            evidence_refs=[option.option_id],
            obligation_evidence={item: [option.option_id] for item in goal.obligations},
        )

    def test_builds_and_runs_real_provider_backed_session(self):
        request = SearchRequest(
            "find and verify evidence",
            obligations=("evidence coverage",),
            provider_ids=("fake",),
            max_steps=5,
            max_rounds=5,
        )
        with tempfile.TemporaryDirectory() as temp:
            request = SearchRequest(**{**request.__dict__, "checkpoint_dir": temp})
            session = initialize_search(
                request, registry=self._registry(), executor=self._executor
            )
            report = session.run()
            self.assertEqual(report.steps, 1)
            self.assertEqual(session.plan.provider_ids, ("fake",))
            self.assertTrue((Path(temp) / "plan.json").exists())
            self.assertTrue((Path(temp) / "ledger.json").exists())
            saved = json.loads((Path(temp) / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["steps"], 1)

    def test_default_plan_is_domain_neutral(self):
        plan = SearchBootstrapper(self._registry()).compile_plan(
            SearchRequest("study an unknown topic")
        )
        self.assertEqual([x.component_id for x in plan.components], ["root"])
        self.assertTrue(plan.goal.constraints["open_world"])
        self.assertEqual(len(plan.goal.obligations), 3)

    def test_missing_provider_fails_instead_of_running_demo(self):
        with self.assertRaises(SearchInitializationError):
            initialize_search(
                SearchRequest("real search", provider_ids=("missing",)),
                registry=self._registry(),
                executor=self._executor,
            )

    def test_missing_executor_fails(self):
        with self.assertRaises(SearchInitializationError):
            initialize_search(
                SearchRequest("real search", provider_ids=("fake",)),
                registry=self._registry(),
                executor=None,
            )

    def test_provider_factory_receives_selected_plan(self):
        seen = []
        registry = ProviderRegistry()

        def factory(plan):
            seen.append(plan.provider_ids)
            return lambda region, cursor, agent, coordinator: ExpansionBatch(exhausted=True)

        registry.register("fake", factory)
        request = SearchRequest("plan visibility", provider_ids=("fake",))
        initialize_search(request, registry=registry, executor=self._executor)
        self.assertEqual(seen, [("fake",)])

    def test_real_generator_can_be_used_without_provider_registry(self):
        def generator(component, start, count):
            if start:
                return ExpansionBatch([], exhausted=True)
            return ExpansionBatch(
                [Option("generated-1", component.component_id, "generated")], exhausted=True
            )

        session = initialize_search(
            SearchRequest(
                "generator search", obligations=("evidence coverage",), max_steps=3,
                components=(DomainComponent("root", "root", bounded=True),),
            ),
            registry=ProviderRegistry(), executor=self._executor,
            generators={"root": generator},
        )
        report = session.run()
        self.assertEqual(report.steps, 1)


if __name__ == "__main__":
    unittest.main()
