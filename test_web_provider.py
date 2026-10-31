import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from search_domain import Option, SearchCursor
from search_domain.web_provider import (
    WebEvidenceExecutor,
    WebSearchProvider,
    _BingResultParser,
    _matches_site_constraint,
)


class WebProviderTests(unittest.TestCase):
    def _plan(self, metadata):
        request = SimpleNamespace(metadata=metadata, checkpoint_dir=None)
        goal = SimpleNamespace(statement="test search")
        return SimpleNamespace(request=request, goal=goal)

    def test_bing_parser_extracts_title_url_and_snippet(self):
        parser = _BingResultParser()
        parser.feed(
            '<li class="b_algo"><h2><a href="https://example.test/a">'
            'A result</a></h2><p>Useful snippet text.</p></li>'
        )
        self.assertEqual(parser.results, [{
            "title": "A result",
            "url": "https://example.test/a",
            "snippet": "Useful snippet text.",
        }])

    def test_seed_urls_are_emitted_as_normal_options_and_persisted(self):
        with tempfile.TemporaryDirectory() as temp:
            plan = self._plan({
                "seed_urls": ({
                    "title": "Seed source",
                    "url": "https://example.test/source",
                    "snippet": "seed evidence",
                },),
                "query_variants": ("ignored query",),
            })
            provider = WebSearchProvider(plan, output_dir=Path(temp))
            batch = provider(
                SimpleNamespace(region_id="root"),
                SearchCursor("web-search", "initial", 0),
                None,
                None,
            )
            self.assertEqual(len(batch.options), 1)
            self.assertEqual(batch.options[0].evidence_refs, ["https://example.test/source"])
            self.assertEqual(provider.records[0]["query"], "seed")
            self.assertTrue((Path(temp) / "records.json").exists())

    def test_cursor_identity_follows_mounted_provider_route(self):
        plan = self._plan({
            "provider_id": "web-mechanisms",
            "seed_urls": ({"title": "Seed", "url": "https://example.test/source"},),
            "query_variants": ("fracture metal",),
        })
        provider = WebSearchProvider(plan)
        batch = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-mechanisms", "initial", 0),
            None,
            None,
        )
        self.assertEqual(batch.cursor.provider_id, "web-mechanisms")

    def test_query_cursor_does_not_replay_seed_urls(self):
        plan = self._plan({
            "seed_urls": ({"title": "Seed", "url": "https://example.test/seed"},),
            "query_variants": ("finite element agent",),
        })
        provider = WebSearchProvider(plan)
        provider._fetch = lambda query, page: ("", [{
            "title": "Finite element agent benchmark",
            "url": "https://example.test/query",
            "snippet": "agent benchmark",
        }])
        batch = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-search", "bing-html", 1, query="finite element agent", metadata={"query_index": 0, "page": 0}),
            None,
            None,
        )
        self.assertEqual(batch.options[0].evidence_refs, ["https://example.test/query"])
        self.assertEqual(provider.records[0]["query"], "finite element agent")

    def test_query_results_are_filtered_by_term_overlap(self):
        plan = self._plan({"query_variants": ("finite element agent",), "min_query_terms": 2})
        provider = WebSearchProvider(plan)
        provider._fetch = lambda query, page: ("", [
            {"title": "Finite element agent benchmark", "url": "https://example.test/good", "snippet": "agent benchmark"},
            {"title": "Unrelated cooking page", "url": "https://example.test/bad", "snippet": "recipes and meals"},
        ])
        batch = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-search", "initial", 0),
            None,
            None,
        )
        self.assertEqual([option.evidence_refs[0] for option in batch.options], ["https://example.test/good"])
        self.assertEqual(batch.filtered, 1)

    def test_high_recall_mode_keeps_low_overlap_rows_and_expands_queries(self):
        plan = self._plan({
            "query_variants": ("agent mechanics",),
            "min_query_terms": 2,
            "retain_low_relevance": True,
            "max_query_variants": 3,
            "max_pages_per_query": 2,
        })
        provider = WebSearchProvider(plan)
        provider._fetch = lambda query, page: ("", [{
            "title": "Novel catalyst framework",
            "url": f"https://example.test/{page}",
            "snippet": "specialized discovery route",
        }])
        first = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-search", "default", 0),
            None,
            None,
        )
        self.assertEqual(len(first.options), 1)
        self.assertEqual(first.filtered, 0)
        self.assertEqual(first.cursor.metadata["page"], 1)
        self.assertGreater(len(first.cursor.metadata["queries"]), 1)
        self.assertTrue(provider.query_expansion_log)

    def test_expansion_term_allowlist_blocks_topic_drift(self):
        plan = self._plan({
            "query_variants": ("molecular dynamics fracture metal",),
            "retain_low_relevance": True,
            "max_query_variants": 8,
            "expansion_term_allowlist": ("fracture", "metal"),
        })
        provider = WebSearchProvider(plan)
        provider._fetch = lambda query, page: ("", [{
            "title": "Fashion review and shopping guide",
            "url": "https://example.test/noise",
            "snippet": "review shopping guide",
        }])
        batch = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-search", "default", 0),
            None,
            None,
        )
        self.assertEqual(batch.cursor.metadata["queries"], ["molecular dynamics fracture metal"])
        self.assertEqual(provider.query_expansion_log, [])

    def test_query_budget_is_reported_as_truncation(self):
        plan = self._plan({
            "query_variants": ("agent mechanics",),
            "retain_low_relevance": True,
            "max_query_variants": 1,
            "max_pages_per_query": 1,
        })
        provider = WebSearchProvider(plan)
        provider._fetch = lambda query, page: ("", [{
            "title": "Novel catalyst framework",
            "url": "https://example.test/only",
            "snippet": "specialized discovery route",
        }])
        batch = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-search", "default", 0),
            None,
            None,
        )
        self.assertTrue(batch.truncated)
        self.assertTrue(batch.paused)
        self.assertFalse(batch.exhausted)

    def test_zero_query_and_page_caps_enable_provider_unbounded_mode(self):
        plan = self._plan({
            "query_variants": ("agent mechanics",),
            "retain_low_relevance": True,
            "max_query_variants": 0,
            "max_pages_per_query": 0,
            "expansion_terms_per_page": 1,
        })
        provider = WebSearchProvider(plan)
        calls = []

        def fetch(query, page):
            calls.append((query, page))
            return "", [{
                "title": f"New branch {page}",
                "url": f"https://example.test/{page}",
                "snippet": "agent mechanics branch",
            }]

        provider._fetch = fetch
        first = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-search", "default", 0),
            None,
            None,
        )
        self.assertIsNone(provider.max_pages)
        self.assertIsNone(provider.max_query_variants)
        self.assertEqual(first.cursor.metadata["page"], 1)
        self.assertFalse(first.truncated)
        self.assertFalse(first.exhausted)

    def test_unbounded_pagination_rotates_queries_fairly(self):
        plan = self._plan({
            "query_variants": ("first branch", "second branch"),
            "retain_low_relevance": True,
            "max_query_variants": 0,
            "max_pages_per_query": 0,
            "page_quantum": 2,
        })
        provider = WebSearchProvider(plan)
        provider._fetch = lambda query, page: ("", [{
            "title": f"{query} {page}",
            "url": f"https://example.test/{query.replace(' ', '-')}/{page}",
            "snippet": query,
        }])
        cursor = SearchCursor("web-search", "default", 0)
        seen = []
        for _ in range(3):
            batch = provider(SimpleNamespace(region_id="root"), cursor, None, None)
            seen.append(batch.cursor.query)
            cursor = batch.cursor
        self.assertEqual(seen[:2], ["first branch", "first branch"])
        self.assertEqual(seen[2], "second branch")

    def test_site_query_constraint_rejects_unrelated_host(self):
        self.assertTrue(_matches_site_constraint("site:example.com agent", "https://docs.example.com/a"))
        self.assertFalse(_matches_site_constraint("site:example.com agent", "https://other.test/a"))

    def test_high_recall_mode_retains_site_mismatch_with_annotation(self):
        plan = self._plan({
            "query_variants": ("site:example.com agent",),
            "retain_low_relevance": True,
            "retain_site_mismatch": True,
        })
        provider = WebSearchProvider(plan)
        provider._fetch = lambda query, page: ("", [{
            "title": "Agent source",
            "url": "https://other.test/source",
            "snippet": "agent source",
        }])
        batch = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-search", "default", 0),
            None,
            None,
        )
        self.assertEqual(len(batch.options), 1)
        self.assertTrue(provider.records[0]["site_mismatch"])

    def test_provider_does_not_create_demo_records_when_empty(self):
        plan = self._plan({"query_variants": ("no match",), "min_query_terms": 2})
        provider = WebSearchProvider(plan)
        provider._fetch = lambda query, page: ("", [{"title": "Noise", "url": "https://example.test/noise", "snippet": "other words"}])
        batch = provider(
            SimpleNamespace(region_id="root"),
            SearchCursor("web-search", "initial", 0),
            None,
            None,
        )
        self.assertEqual(batch.options, [])
        self.assertEqual(provider.records, [])
        self.assertNotIn("demo", repr(provider).lower())

    def test_transport_error_is_raised_for_coordinator_retry(self):
        provider = WebSearchProvider(self._plan({"query_variants": ("transport",)}))
        provider._fetch = lambda query, page: (_ for _ in ()).throw(OSError("offline"))
        with self.assertRaises(OSError):
            provider(SimpleNamespace(region_id="root"), SearchCursor("web-search", "default", 0), None, None)

    def test_fetch_budget_record_is_persisted(self):
        with tempfile.TemporaryDirectory() as temp:
            executor = WebEvidenceExecutor(output_dir=Path(temp), max_fetches=0)
            executor(Option("o1", "root", "budgeted", evidence_refs=["https://example.test/source"]), SimpleNamespace(obligations=("evidence",)))
            saved = (Path(temp) / "executions.json").read_text(encoding="utf-8")
            self.assertIn("fetch_budget_reached", saved)


if __name__ == "__main__":
    unittest.main()
