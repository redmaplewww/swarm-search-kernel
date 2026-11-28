import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from search_domain import SearchCursor
from weno_provider_campaign import LiteratureProviders, QUERIES, METHOD_PATTERN, SEED_DOIS
from audit_weno_campaign import (
    build_expansion_windows,
    build_refinement_gap_record,
    build_task_scale_estimate,
)
import re


class LiteratureProviderTests(unittest.TestCase):
    def test_deferred_refinement_gap_separates_zero_yield_from_failed_requests(self):
        previous = [
            {'index': i, 'provider': 'crossref', 'novel': 0 if i <= 11 else 3,
             'duplicates': 54}
            for i in range(1, 25)
        ]
        previous[-1]['novel'] = 8
        recent_yields = [0] * 17 + [3, 3, 3, 3, 3, 2]
        recent_duplicates = [38] * 22 + [56]
        latest = [
            {'index': i + 25, 'provider': 'openalex', 'novel': novel,
             'duplicates': duplicates}
            for i, (novel, duplicates) in enumerate(zip(recent_yields, recent_duplicates))
        ]
        latest.append({'index': 48, 'provider': 'openalex',
                       'error': 'HTTP Error 429: Too Many Requests'})

        gap = build_refinement_gap_record(previous + latest)

        self.assertEqual(gap['status'], 'deferred')
        self.assertEqual(gap['latest_window']['novel_candidates'], 17)
        self.assertEqual(gap['latest_window']['successful_requests'], 23)
        self.assertEqual(gap['latest_window']['zero_yield_successful_requests'], 17)
        self.assertEqual(gap['latest_window']['duplicate_records'], 892)
        self.assertEqual(gap['latest_window']['failed_requests'], 1)
        self.assertEqual(gap['latest_window']['errors_by_status'], {'429': 1})
        self.assertEqual(gap['previous_window']['request_count'], 24)
        self.assertEqual(gap['previous_window']['novel_candidates'], 44)

    def test_audit_windows_reconstruct_yield_and_route_coverage_without_double_counting(self):
        history = [
            {'provider_id': 'crossref', 'novel': 2, 'new_discoveries': 99,
             'duplicates': 1, 'notes': 'query=WENO; page=1'},
            {'provider_id': 'openalex', 'novel': 0,
             'notes': 'query=alias; page=1'},
            {'provider_id': 'crossref', 'novel': 3,
             'notes': 'query=alias; page=2'},
        ]
        windows = build_expansion_windows(history, ['WENO', 'alias'], window_size=2)
        self.assertEqual(len(windows), 2)
        self.assertTrue(windows[0]['complete_window'])
        self.assertFalse(windows[1]['complete_window'])
        self.assertEqual(windows[0]['new_candidates'], 2)
        self.assertEqual(windows[0]['cumulative_database_routes_touched'], 2)
        self.assertEqual(windows[0]['zero_yield_calls'], 1)
        self.assertEqual(windows[1]['new_candidates'], 3)
        self.assertEqual(windows[1]['cumulative_new_candidates'], 5)
        self.assertEqual(windows[1]['cumulative_query_coverage']['crossref'], 2)

    def test_audit_windows_align_candidate_scale_with_event_provenance(self):
        history = [
            {'provider_id': 'crossref', 'novel': 2, 'notes': 'query=WENO'},
            {'provider_id': 'openalex', 'novel': 1, 'notes': 'query=alias'},
        ]
        rows = [
            {'provenance': 'crossref', 'title': 'Euler equation WENO'},
            {'provenance': 'crossref', 'title': 'New WENO weights'},
            {'provenance': 'openalex', 'title': 'Compressible flow method'},
        ]
        windows = build_expansion_windows(
            history, ['WENO', 'alias'], window_size=1, candidate_records=rows,
            baseline_records=4, baseline_fluid_hints=1,
            fluid_pattern=r'fluid|euler|compressible')
        self.assertEqual(windows[0]['new_fluid_title_hints'], 1)
        self.assertEqual(windows[0]['cumulative_metadata_candidates'], 6)
        self.assertEqual(windows[0]['cumulative_fluid_title_hints'], 2)
        self.assertEqual(windows[1]['new_fluid_title_hints'], 1)
        self.assertEqual(windows[1]['cumulative_metadata_candidates'], 7)
        self.assertEqual(windows[1]['cumulative_fluid_title_hints'], 3)

    def test_task_scale_estimate_labels_subjective_progress_and_keeps_denominators_separate(self):
        estimate = build_task_scale_estimate(
            candidate_count=2000, fluid_hint_count=545, curated_seed_count=51,
            exhausted_routes=6, declared_routes=78, screened_count=0,
            routes_touched=78, citation_seeds_touched=5)
        self.assertAlmostEqual(estimate['weighted_whole_task_progress'], 0.3946, places=3)
        self.assertEqual(estimate['whole_task_progress_display'], '约 39%；主观估计区间约 29%–49%')
        self.assertEqual(estimate['subjective_literature_capture_range'], [0.15, 0.40])
        self.assertEqual(estimate['confidence_in_literature_capture_range'], 0.20)
        self.assertEqual(estimate['candidate_scale']['deduplicated_metadata_candidates'], 2000)
        self.assertEqual(estimate['candidate_scale']['estimated_total_in_scope_corpus_for_planning'], [500, 1500])
        self.assertIn('不是经过历史任务校准', estimate['confidence_semantics'])

    def test_historical_weighted_eno_alias_is_retained(self):
        self.assertIsNotNone(re.search(METHOD_PATTERN, 'Efficient Implementation of Weighted ENO Schemes', re.I))
        from weno_provider_campaign import LEGACY_QUERIES, normalize_query_states
        self.assertIn(LEGACY_QUERIES[1], normalize_query_states({'1': {'offset': 200}}))

    def test_query_round_robin_keeps_cursor_depth_and_explicit_relevance_sort(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider = LiteratureProviders(Path(tmp), [], page_size=1)
            urls = []
            def get(source, url):
                urls.append(url)
                provider.requests.append({})
                return {'message': {'items': [{'DOI': f'10.test/{len(urls)}', 'title': [f'WENO flow {len(urls)}']}],
                                    'next-cursor': f'cursor-{len(urls)}'}}
            provider.get = get
            cursor = SearchCursor('crossref')
            for _ in range(len(QUERIES) + 1):
                batch = provider.crossref(None, cursor, None, None)
                cursor = batch.cursor
            first = parse_qs(urlparse(urls[0]).query)
            revisit = parse_qs(urlparse(urls[-1]).query)
            self.assertEqual(first['sort'], ['score'])
            self.assertEqual(first['cursor'], ['*'])
            self.assertEqual(revisit['cursor'], ['cursor-1'])
            self.assertEqual(revisit['query.bibliographic'], first['query.bibliographic'])
            self.assertFalse(batch.exhausted)
            self.assertEqual(len(provider.records), len(QUERIES) + 1)

    def test_crossref_legacy_offset_state_migrates_through_cursor_without_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider = LiteratureProviders(Path(tmp), [], page_size=1)
            urls = []
            def get(source, url):
                urls.append(url)
                provider.requests.append({})
                index = len(urls)
                return {'message': {'items': [{'DOI': f'10.test/seek-{index}', 'title': [f'WENO flow {index}']}],
                                    'next-cursor': f'cursor-{index}'}}
            provider.get = get
            states = {term: {'done': True, 'exhausted': True} for term in QUERIES[1:]}
            states[QUERIES[0]] = {'offset': 2, 'done': False}
            cursor = SearchCursor('crossref', metadata={'query_index': 0, 'query_states': states})
            first = provider.crossref(None, cursor, None, None)
            second = provider.crossref(None, first.cursor, None, None)
            third = provider.crossref(None, second.cursor, None, None)
            self.assertEqual(parse_qs(urlparse(urls[0]).query)['cursor'], ['*'])
            self.assertEqual(parse_qs(urlparse(urls[1]).query)['cursor'], ['cursor-1'])
            self.assertEqual(parse_qs(urlparse(urls[2]).query)['cursor'], ['cursor-2'])
            self.assertEqual([x.title for x in first.options + second.options], [])
            self.assertEqual([x.title for x in third.options], ['WENO flow 3'])
            self.assertFalse(third.truncated)

    def test_adapter_reports_raw_matched_filtered_and_duplicate_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider = LiteratureProviders(Path(tmp), [])
            provider.requests.append({})
            options, matched, duplicates = provider.options([
                {'title': 'WENO flow', 'doi': '10.test/1', 'url': 'u'},
                {'title': 'Ordinary fluid flow', 'doi': '10.test/2', 'url': 'u'},
                {'title': 'WENO flow', 'doi': '10.test/1', 'url': 'u'},
            ], 'test')
            self.assertEqual((len(options), matched, duplicates), (1, 2, 1))
            self.assertEqual(provider.requests[-1]['returned'], 3)
            self.assertEqual(provider.requests[-1]['filtered'], 1)

    def test_reference_queue_resumes_in_a_new_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            def configure(provider):
                def get(source, url):
                    provider.requests.append({})
                    return {'message': {'title': ['WENO reference ' + url], 'DOI': '10.test/a',
                                        'reference': [{'DOI': '10.test/b'}]}}
                provider.get = get
            first = LiteratureProviders(Path(tmp), [])
            configure(first)
            batch = first.backward(None, SearchCursor('backward'), None, None)
            restored = LiteratureProviders(Path(tmp), [])
            configure(restored)
            second = restored.backward(None, batch.cursor, None, None)
            self.assertEqual(second.cursor.offset, 2)
            self.assertIn('10.test/b', second.cursor.metadata['seen'])
            self.assertEqual(len(restored.records), 2)

    def test_forward_citation_provider_resolves_and_paginates_multiple_seeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider = LiteratureProviders(Path(tmp), [], page_size=1)
            def get(source, url):
                provider.requests.append({})
                if '/works/https://doi.org/' in url:
                    doi = unquote(url.rsplit('/', 1)[-1])
                    index = SEED_DOIS.index(doi)
                    return {'id': f'https://openalex.org/W{index + 1}'}
                return {'results': []}
            provider.get = get
            cursor = SearchCursor('citations')
            for _ in SEED_DOIS:
                batch = provider.citations(None, cursor, None, None)
                cursor = batch.cursor
            self.assertEqual(cursor.metadata['seed_resolve_index'], len(SEED_DOIS))
            self.assertEqual(len(cursor.metadata['seeds']), len(SEED_DOIS))
            batch = provider.citations(None, cursor, None, None)
            self.assertEqual(batch.cursor.metadata['seed_index'], 1)
            self.assertFalse(batch.exhausted)

    def test_forward_citation_seed_page_state_round_trips_between_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            def configure(provider):
                def get(source, url):
                    provider.requests.append({})
                    if '/works/https://doi.org/' in url:
                        return {'id': 'https://openalex.org/Wseed'}
                    if 'page=1' in url:
                        return {'results': [{'id': 'W1', 'title': 'WENO paper', 'authorships': [],
                                             'referenced_works': []}], 'meta': {'count': 4}}
                    return {'results': [], 'meta': {'count': 4}}
                provider.get = get
            first = LiteratureProviders(Path(tmp), [], page_size=1)
            configure(first)
            metadata = {'seeds': ['Wseed'], 'seed_resolve_index': len(SEED_DOIS), 'seed_index': 0}
            batch = first.citations(None, SearchCursor('citations', metadata=metadata), None, None)
            restored = LiteratureProviders(Path(tmp), [])
            configure(restored)
            next_batch = restored.citations(None, batch.cursor, None, None)
            self.assertEqual(next_batch.cursor.metadata['seed_states']['Wseed']['page'], 3)
            self.assertTrue(next_batch.exhausted)


if __name__ == '__main__':
    unittest.main()
