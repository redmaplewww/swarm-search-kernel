from io import BytesIO
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import search_domain.web_provider as web_provider_module
from search_domain import Option, SearchCursor
from search_domain.web_provider import (
    WebEvidenceExecutor,
    WebSearchProvider,
    _BingResultParser,
    _ResultParser,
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

    def test_duckduckgo_parser_extracts_result_and_unwraps_redirect(self):
        parser = _ResultParser()
        parser.feed(
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.test%2Fa">'
            '<b>Metal fracture paper</b></a>'
            '<div class="result__snippet">A molecular dynamics study.</div>'
        )
        self.assertEqual(parser.results, [{
            "title": "Metal fracture paper",
            "url": "https://example.test/a",
            "snippet": "A molecular dynamics study.",
        }])

    def test_duckduckgo_is_default_and_uses_ten_result_page_offsets(self):
        class FakeResponse(BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

        html = (
            '<a class="result__a" href="https://example.test/a">Metal fracture</a>'
            '<div class="result__snippet">Molecular dynamics study.</div>'
        ).encode()
        provider = WebSearchProvider(
            self._plan({"query_variants": ("molecular dynamics metal fracture",),
                        "web_request_interval_seconds": 0})
        )
        with patch("search_domain.web_provider.urlopen", side_effect=lambda request, timeout: FakeResponse(html)) as open_url:
            _, rows = provider._fetch("molecular dynamics metal fracture", 1)
        self.assertEqual(provider.search_engine, "duckduckgo")
        self.assertEqual(len(rows), 1)
        self.assertIn("html.duckduckgo.com/html/", open_url.call_args.args[0].full_url)
        self.assertIn("&s=10", open_url.call_args.args[0].full_url)

    def test_duckduckgo_challenge_is_logged_and_raised(self):
        class FakeResponse(BytesIO):
            status = 202

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

        with tempfile.TemporaryDirectory() as temp:
            provider = WebSearchProvider(
                self._plan({"web_request_interval_seconds": 0}), output_dir=Path(temp)
            )
            try:
                with patch(
                    "search_domain.web_provider.urlopen",
                    return_value=FakeResponse(b"<html>anomaly.js bots use DuckDuckGo too</html>"),
                ) as open_url:
                    with self.assertRaisesRegex(RuntimeError, "anti-bot challenge"):
                        provider._fetch("metal fracture", 0)
                    with self.assertRaisesRegex(RuntimeError, "paused"):
                        provider._fetch("metal fracture", 1)
                    self.assertEqual(open_url.call_count, 1)
                self.assertIn("anti-bot challenge", provider.request_log[0]["error"])
                self.assertTrue((Path(temp) / "raw" / "0001.html").exists())
            finally:
                web_provider_module._WEB_CHALLENGE_UNTIL = 0

    def test_unrecognized_response_is_not_treated_as_exhausted_search(self):
        provider = WebSearchProvider(self._plan({"web_request_interval_seconds": 0}))
        with patch("search_domain.web_provider.urlopen",
                   return_value=BytesIO(b"<html>Please enable JavaScript</html>")):
            with self.assertRaisesRegex(RuntimeError, "no recognizable search results"):
                provider._fetch("metal fracture", 0)
        with patch("search_domain.web_provider.urlopen",
                   return_value=BytesIO(b'<html><div class="no-results">No results found</div></html>')):
            _, rows = provider._fetch("metal fracture", 0)
        self.assertEqual(rows, [])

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

    def test_expansion_replaces_previous_facet_and_survives_cursor_restore(self):
        metadata = {
            "query_variants": ('"molecular dynamics" metal fracture',),
            "query_core": '"molecular dynamics" metal fracture',
            "expansion_term_allowlist": ("copper", "nickel"),
            "expansion_terms_per_page": 1,
            "max_pages_per_query": 1,
            "max_query_variants": 8,
        }
        provider = WebSearchProvider(self._plan(metadata))
        rows = [
            {"title": "Molecular dynamics metal fracture copper",
             "snippet": "", "url": "https://example.test/copper"}
        ]
        provider._fetch = lambda query, page: ("", rows)
        first = provider(SimpleNamespace(region_id="root"),
                         SearchCursor("web-search", "initial", 0), None, None)
        self.assertIn('"molecular dynamics" metal fracture copper', first.cursor.metadata["queries"])
        restored = WebSearchProvider(self._plan(metadata))
        restored._fetch = lambda query, page: ("", [{
            "title": "Molecular dynamics metal fracture nickel",
            "snippet": "", "url": "https://example.test/nickel",
        }])
        second = restored(SimpleNamespace(region_id="root"), first.cursor, None, None)
        self.assertIn('"molecular dynamics" metal fracture nickel', second.cursor.metadata["queries"])
        self.assertNotIn('"molecular dynamics" metal fracture copper nickel',
                         second.cursor.metadata["queries"])

    def test_rejected_results_are_auditable_and_cannot_generate_branches(self):
        with tempfile.TemporaryDirectory() as temp:
            provider = WebSearchProvider(self._plan({
                "query_variants": ("molecular dynamics metal fracture",),
                "expansion_term_allowlist": ("biology",),
            }), output_dir=Path(temp))
            provider._fetch = lambda query, page: ("", [{
                "title": "Molecular biology", "url": "https://example.test/noise", "snippet": "",
            }])
            provider(SimpleNamespace(region_id="root"),
                     SearchCursor("web-search", "initial", 0), None, None)
            self.assertEqual(provider.query_expansion_log, [])
            self.assertEqual(provider.result_log[0]["decision"], "low_term_overlap")
            self.assertTrue((Path(temp) / "result_decisions.json").exists())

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

    def test_unbounded_pagination_advances_each_query_without_repeating_pages(self):
        plan = self._plan({
            "query_variants": ("first branch", "second branch"),
            "retain_low_relevance": True,
            "max_query_variants": 3,
            "max_pages_per_query": 0,
            "page_quantum": 1,
            "web_request_interval_seconds": 0,
        })
        provider = WebSearchProvider(plan)
        calls = []

        def fetch(query, page):
            calls.append((query, page))
            if page >= 2:
                return "", []
            slug = query.replace(" ", "-")
            return "", [{
                "title": query,
                "url": f"https://example.test/{slug}/{page}",
                "snippet": query,
            }]

        provider._fetch = fetch
        cursor = SearchCursor("web-search", "initial", 0)
        while True:
            batch = provider(SimpleNamespace(region_id="root"), cursor, None, None)
            cursor = batch.cursor
            if batch.exhausted or batch.truncated:
                break
        self.assertEqual(calls, [
            ("first branch", 0),
            ("second branch", 0),
            ("first branch", 1),
            ("second branch", 1),
            ("first branch", 2),
            ("second branch", 2),
        ])
        self.assertTrue(batch.exhausted)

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
