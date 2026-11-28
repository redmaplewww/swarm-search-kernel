"""Live, resumable metadata expansion through the generic swarm Providers.

This collects candidates, not evidence that a numerical method is correct.
Raw responses, query cursors and request yields are retained for audit.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import html
import json
import re
import time
from dataclasses import asdict
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from search_domain import (AgentState, DomainComponent, ExpansionBatch, Observation,
                           Option, SearchCursor, SearchLedger, SwarmCoordinator,
                           SwarmSearchEngine, vectorize_goal)


QUERIES = [
    'WENO', 'weighted essentially non oscillatory', 'TENO compressible',
    'HWENO', 'CWENO', 'weighted compact nonlinear', 'WENO adaptive order',
    'WENO entropy positivity', 'WENO shallow water', 'WENO turbulence',
    'WENO multiphase', 'WENO machine learning', 'WENO unstructured',
    'mapped WENO', 'WENO-JS', 'WENO-M', 'WENO-Z', 'WENO-Z+', 'WENO-CU6',
    'WENO-AO', 'WENO-AON', 'WENO-NM', 'WENO-ZQ', 'WENO-eta', 'compact WENO',
    'central WENO', 'characteristic-wise WENO', 'finite difference WENO',
    'finite volume WENO', 'well-balanced WENO', 'positivity-preserving WENO',
    'entropy-stable WENO', 'WENO discontinuous Galerkin', 'WENO triangular mesh',
    'WENO cut-cell', 'WENO immersed boundary', 'WENO magnetohydrodynamics',
    'WENO reactive flow', 'WENO large eddy simulation',
]
LEGACY_QUERIES = [
    'WENO', 'weighted essentially non oscillatory', 'TENO compressible',
    'HWENO', 'CWENO', 'weighted compact nonlinear', 'WENO adaptive order',
    'WENO entropy positivity', 'WENO shallow water', 'WENO turbulence',
    'WENO multiphase', 'WENO machine learning', 'WENO unstructured',
]
METHOD_PATTERN = r'\b(?:WENO\w*|HWENO|CWENO\w*|TENO\w*|WCNS\w*)\b|essentially\s+non.?oscillat|weighted\s+(?:compact\s+nonlinear|ENO)'
SEED_DOIS = [
    '10.1006/jcph.1996.0130',  # Jiang-Shu WENO-JS
    '10.1016/j.jcp.2007.11.038',  # Borges et al., WENO-Z
    '10.1016/j.jcp.2005.01.023',  # Henrick et al., mapped WENO
    '10.1006/jcph.1998.6165',  # Hu-Shu, triangular meshes
    '10.1006/jcph.2000.6443',  # Balsara-Shu, MPWENO
]


def normalize_doi(value):
    value = (value or '').strip()
    value = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', value, flags=re.I)
    value = re.sub(r'^https?://api\.crossref\.org/works/', '', value, flags=re.I)
    value = re.sub(r'^doi:\s*', '', value, flags=re.I)
    return value.split('?', 1)[0].lower().strip().rstrip('/')


def title_key(value):
    return re.sub(r'[^a-z0-9]', '', html.unescape(value).lower())


def normalize_query_states(raw_states):
    normalized = {}
    for key, value in raw_states.items():
        query = key
        if str(key).isdigit() and int(key) < len(LEGACY_QUERIES):
            query = LEGACY_QUERIES[int(key)]
        normalized[query] = value
    return normalized


class LiteratureProviders:
    def __init__(self, outdir, baseline, page_size=100, timeout=12):
        self.outdir = outdir
        self.rawdir = outdir / 'raw'
        self.rawdir.mkdir(parents=True, exist_ok=True)
        self.page_size = page_size
        self.timeout = timeout
        self.records = {}
        self.titles = set()
        self.dois = set()
        self.requests = []
        self.seeds = []
        self.seed_index = 0
        self.seed_loaded = False
        self.edge_count = 0
        if (outdir / 'new_candidates.json').exists():
            saved = json.loads((outdir / 'new_candidates.json').read_text(encoding='utf-8'))
            self.records = { 'lit-' + hashlib.sha256((normalize_doi(x.get('doi')) or title_key(x['title'])).encode()).hexdigest()[:20]: x for x in saved }
            baseline = list(baseline) + saved
        if (outdir / 'requests.json').exists():
            self.requests = json.loads((outdir / 'requests.json').read_text(encoding='utf-8'))
        for item in baseline:
            self.titles.add(title_key(item['title']))
            if item.get('doi'):
                self.dois.add(normalize_doi(item['doi']))
            doi = normalize_doi(item.get('doi') or item.get('url', ''))
            if doi.startswith('10.'):
                self.dois.add(doi)

    def get(self, provider, url):
        index = len(self.requests) + 1
        record = {'index': index, 'provider': provider, 'url': url}
        self.requests.append(record)
        started = time.monotonic()
        try:
            req = Request(url, headers={'User-Agent': 'WENO-literature-audit/1.0'})
            with urlopen(req, timeout=self.timeout) as response:
                raw = response.read()
                record['http_status'] = response.status
            data = json.loads(raw)
            (self.rawdir / f'{index:04d}.json').write_bytes(raw)
            record['raw_file'] = f'raw/{index:04d}.json'
            return data
        except Exception as exc:
            record['error'] = f'{type(exc).__name__}: {exc}'
            status = getattr(exc, 'code', None)
            headers = getattr(exc, 'headers', None)
            if status is not None:
                record['http_status'] = int(status)
            if headers is not None and headers.get('Retry-After'):
                record['retry_after'] = headers.get('Retry-After')
            raise
        finally:
            record['seconds'] = round(time.monotonic() - started, 3)
            self.save()

    def save(self):
        (self.outdir / 'requests.json').write_text(json.dumps(self.requests, ensure_ascii=False, indent=2), encoding='utf-8')
        (self.outdir / 'new_candidates.json').write_text(json.dumps(list(self.records.values()), ensure_ascii=False, indent=2), encoding='utf-8')

    def options(self, items, provider):
        result = []
        kept = 0
        duplicates = 0
        for row in items:
            title = html.unescape(row['title'])
            # Broad method candidates remain for later scope screening. No hard
            # fluid-word intersection that would lose general WENO theory.
            if not re.search(METHOD_PATTERN, title, re.I):
                continue
            kept += 1
            doi = normalize_doi(row.get('doi'))
            key = title_key(title)
            if key in self.titles or (doi and doi in self.dois):
                duplicates += 1
                continue
            self.titles.add(key)
            if doi:
                self.dois.add(doi)
            oid = 'lit-' + hashlib.sha256((doi or key).encode()).hexdigest()[:20]
            row.update(title=title, doi=doi, provenance=provider,
                       scope_status='candidate_requires_scope_screening',
                       evidence_level='bibliographic_metadata')
            self.records[oid] = row
            result.append(Option(oid, 'literature', title, evidence_refs=[row['url']],
                                 actions=['screen_metadata'], expected_gain=0.6))
        self.requests[-1].update(returned=len(items), term_matched=kept, filtered=len(items) - kept,
                                  duplicates=duplicates, novel=len(result))
        self.save()
        return result, kept, duplicates

    def crossref(self, region, cursor, agent, shared):
        qindex = cursor.metadata.get('query_index', 0)
        states = normalize_query_states(cursor.metadata.get('query_states', {}))
        available = [i for i, term in enumerate(QUERIES) if not states.get(term, {}).get('done')]
        if not available:
            return ExpansionBatch(exhausted=True)
        qindex = next((i for i in available if i >= qindex), available[0])
        query = QUERIES[qindex]
        state = dict(states.get(query, {}))
        seek_remaining = int(state.get('seek_remaining', state.get('offset', 0)))
        cursor_token = state.get('token') or '*'
        params = {'query.bibliographic': query, 'rows': self.page_size, 'sort': 'score',
                  'cursor': cursor_token, 'filter': 'until-pub-date:2026-10-22',
                  'select': 'DOI,title,author,published,container-title,URL'}
        msg = self.get('crossref', 'https://api.crossref.org/works?' + urlencode(params))['message']
        self.requests[-1].update(query=query, cursor=cursor_token, seek_remaining=seek_remaining,
                                  total_results=msg.get('total-results'))
        page_items = msg.get('items', [])
        skipped = min(seek_remaining, len(page_items))
        items = page_items[skipped:]
        rows = [{'doi': x.get('DOI'), 'title': (x.get('title') or [''])[0],
                 'year': (x.get('published', {}).get('date-parts') or [[None]])[0][0],
                 'authors': [' '.join([a.get('given', ''), a.get('family', '')]).strip() for a in x.get('author', [])],
                 'venue': (x.get('container-title') or [''])[0], 'url': x.get('URL', '')} for x in items]
        options, matched, duplicates = self.options(rows, 'crossref')
        next_token = msg.get('next-cursor')
        next_seek = max(0, seek_remaining - len(page_items))
        api_exhausted = len(page_items) < self.page_size or not next_token
        states[query] = {'token': next_token, 'seek_remaining': next_seek,
                         'done': api_exhausted, 'exhausted': api_exhausted}
        all_done = all(states.get(term, {}).get('done') for term in QUERIES)
        self.requests[-1].update(returned=len(page_items), pagination_replay_skipped=skipped,
                                  term_matched=matched, filtered=len(items) - matched,
                                  duplicates=duplicates, novel=len(options))
        next_cursor = SearchCursor('crossref', 'pagination_query_variant', cursor.offset + len(items),
                              None, query, {'query_index': (qindex + 1) % len(QUERIES), 'query_states': states})
        return ExpansionBatch(options=options, cursor=next_cursor,
                              examined=len(items), matched=matched, filtered=len(items) - matched,
                              duplicates=duplicates,
                              exhausted=all_done,
                              notes=f'query={query}; relevance cursor pagination; legacy offset rows replay-skipped={skipped}')

    def openalex(self, region, cursor, agent, shared):
        qindex = cursor.metadata.get('query_index', 0)
        states = normalize_query_states(cursor.metadata.get('query_states', {}))
        available = [i for i, term in enumerate(QUERIES) if not states.get(term, {}).get('done')]
        if not available:
            return ExpansionBatch(exhausted=True)
        qindex = next((i for i in available if i >= qindex), available[0])
        query = QUERIES[qindex]
        page = states.get(query, {}).get('page', 1)
        params = {'search': query, 'per_page': self.page_size, 'page': page,
                  'filter': 'to_publication_date:2026-10-22',
                  'select': 'id,doi,title,publication_year,authorships,primary_location,referenced_works'}
        data = self.get('openalex', 'https://api.openalex.org/works?' + urlencode(params))
        self.requests[-1].update(query=query, page=page, total_results=(data.get('meta') or {}).get('count'))
        items = data.get('results', [])
        options, matched, duplicates = self.options([self.oa_row(x) for x in items], 'openalex')
        api_exhausted = len(items) < self.page_size
        capped = page * self.page_size >= 10000 and not api_exhausted
        states[query] = {'page': page + 1, 'done': api_exhausted or capped,
                              'exhausted': api_exhausted, 'truncated': capped}
        all_done = all(states.get(term, {}).get('done') for term in QUERIES)
        return ExpansionBatch(options=options, cursor=SearchCursor('openalex', 'pagination_query_variant',
                              cursor.offset + len(items), None, query,
                              {'query_index': (qindex + 1) % len(QUERIES), 'query_states': states}),
                              examined=len(items), matched=matched, filtered=len(items) - matched,
                              duplicates=duplicates,
                              exhausted=all_done and all(states.get(term, {}).get('exhausted') for term in QUERIES),
                              truncated=all_done and any(states.get(term, {}).get('truncated') for term in QUERIES),
                              paused=all_done and any(states.get(term, {}).get('truncated') for term in QUERIES),
                              notes=f'query={query}; basic paging; depth_cap_reached={capped}; source_exhaustion_unproven')

    @staticmethod
    def oa_row(x):
        location = x.get('primary_location') or {}
        return {'doi': x.get('doi'), 'title': x.get('title') or '', 'year': x.get('publication_year'),
                'authors': [a.get('author', {}).get('display_name', '') for a in x.get('authorships', [])],
                'venue': (location.get('source') or {}).get('display_name'),
                'url': x.get('doi') or x.get('id'), 'openalex_id': x.get('id'),
                'references': x.get('referenced_works', [])}

    def citations(self, region, cursor, agent, shared):
        metadata = dict(cursor.metadata)
        seeds = list(metadata.get('seeds', []))
        resolve_index = int(metadata.get('seed_resolve_index', 0))
        if resolve_index < len(SEED_DOIS):
            doi = SEED_DOIS[resolve_index]
            data = self.get('citations', 'https://api.openalex.org/works/https://doi.org/' + quote(doi, safe=''))
            seeds.append(data['id'].rsplit('/', 1)[-1])
            next_metadata = {'seeds': seeds, 'seed_resolve_index': resolve_index + 1,
                             'seed_index': int(metadata.get('seed_index', 0)), 'page': int(metadata.get('page', 1))}
            return ExpansionBatch(cursor=SearchCursor('citations', 'forward_citations',
                cursor.offset, metadata=next_metadata), examined=1,
                notes=f'resolved independent citation seed {resolve_index + 1}/{len(SEED_DOIS)}')
        seed_index = int(metadata.get('seed_index', 0))
        if seed_index >= len(seeds):
            return ExpansionBatch(cursor=cursor, exhausted=True, notes='all citation seed routes exhausted')
        seed = seeds[seed_index]
        seed_states = dict(metadata.get('seed_states', {}))
        if not seed_states and metadata.get('page'):
            seed_states[seed] = {'page': int(metadata['page']), 'done': False}
        available = [i for i, value in enumerate(seeds) if not seed_states.get(value, {}).get('done')]
        if not available:
            return ExpansionBatch(cursor=cursor, exhausted=True, notes='all citation seed routes exhausted')
        seed_index = next((i for i in available if i >= seed_index), available[0])
        seed = seeds[seed_index]
        page = int(seed_states.get(seed, {}).get('page', 1))
        params = {'filter': 'cites:' + seed + ',to_publication_date:2026-10-22',
                  'per_page': self.page_size, 'page': page,
                  'select': 'id,doi,title,publication_year,authorships,primary_location,referenced_works'}
        data = self.get('citations', 'https://api.openalex.org/works?' + urlencode(params))
        self.requests[-1].update(seed=seed, page=page, total_results=(data.get('meta') or {}).get('count'))
        items = data.get('results', [])
        options, matched, duplicates = self.options([self.oa_row(x) for x in items], 'citations')
        api_exhausted = len(items) < self.page_size
        capped = page * self.page_size >= 10000 and not api_exhausted
        seed_states[seed] = {'page': page + 1, 'done': api_exhausted or capped,
                             'exhausted': api_exhausted, 'truncated': capped}
        all_done = all(seed_states.get(value, {}).get('done') for value in seeds)
        next_seed_index = next((i for i, value in enumerate(seeds)
                                if not seed_states.get(value, {}).get('done')), 0)
        route_exhausted = all_done and all(seed_states.get(value, {}).get('exhausted') for value in seeds)
        route_truncated = all_done and any(seed_states.get(value, {}).get('truncated') for value in seeds)
        return ExpansionBatch(options=options, cursor=SearchCursor('citations', 'forward_citations',
                              cursor.offset + len(items), metadata={'seeds': seeds,
                                  'seed_resolve_index': resolve_index, 'seed_index': next_seed_index,
                                  'seed_states': seed_states}),
                              examined=len(items), matched=matched, filtered=len(items) - matched,
                              duplicates=duplicates, exhausted=route_exhausted,
                              truncated=route_truncated, paused=route_truncated,
                              notes=f'exact-DOI seed {seed_index + 1}/{len(seeds)}; incoming citation basic paging; depth limit 10000')

    def backward(self, region, cursor, agent, shared):
        queue = list(cursor.metadata.get('queue', ['10.1006/jcph.1996.0130']))
        seen = list(cursor.metadata.get('seen', []))
        if not queue:
            return ExpansionBatch(exhausted=True)
        doi = queue.pop(0)
        if doi.startswith('https://openalex.org/'):
            data = self.get('backward', 'https://api.openalex.org/works/' + doi.rsplit('/', 1)[-1])
            row = self.oa_row(data)
            seen.append(doi)
            if re.search(METHOD_PATTERN, row['title'], re.I):
                queue.extend(x for x in row['references'] if x not in seen and x not in queue)
            options, matched, duplicates = self.options([row], 'backward')
            return ExpansionBatch(options=options, cursor=SearchCursor('backward', 'reference_graph',
                cursor.offset + 1, metadata={'queue': queue, 'seen': seen}), examined=1, matched=matched,
                filtered=1-matched, duplicates=duplicates, exhausted=not queue,
                notes=f'OpenAlex reference traversal; pending={len(queue)}')
        data = self.get('backward', 'https://api.crossref.org/works/' + quote(doi, safe=''))['message']
        seen.append(doi)
        title = (data.get('title') or [''])[0]
        refs = [normalize_doi(x.get('DOI')) for x in data.get('reference', []) if x.get('DOI')]
        # Only propagate the method family, while retaining all reference DOIs for audit.
        if re.search(METHOD_PATTERN, title, re.I):
            if not refs:
                fallback = self.get('backward', 'https://api.openalex.org/works/https://doi.org/' + quote(doi, safe=''))
                refs = fallback.get('referenced_works', [])
            queue.extend(x for x in refs if x not in seen and x not in queue)
        rows = [{'doi': doi, 'title': title, 'url': data.get('URL', 'https://doi.org/' + doi),
                 'year': (data.get('published', {}).get('date-parts') or [[None]])[0][0],
                 'authors': [' '.join([a.get('given', ''), a.get('family', '')]).strip() for a in data.get('author', [])],
                 'venue': (data.get('container-title') or [''])[0], 'references': refs}]
        options, matched, duplicates = self.options(rows, 'backward')
        return ExpansionBatch(options=options, cursor=SearchCursor('backward', 'reference_graph',
                              cursor.offset + 1, metadata={'queue': queue, 'seen': seen}), examined=1,
                              matched=matched, filtered=1-matched, duplicates=duplicates, exhausted=not queue,
                              notes=f'exact DOI reference expansion; references={len(refs)}; pending={len(queue)}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--max-expansions', type=int, default=36)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--resume-paused', action='store_true')
    parser.add_argument('--restart-route', action='append', default=[])
    parser.add_argument('--outdir', type=Path, default=Path('artifacts/weno_provider_campaign_2026-10-22'))
    args = parser.parse_args()
    args.outdir.mkdir(parents=True, exist_ok=True)
    baseline = json.loads(Path('artifacts/weno_research_live_2026-10-20-expanded/metadata_citation_catalog_run_full/catalog.json').read_text(encoding='utf-8'))
    providers = LiteratureProviders(args.outdir, baseline)
    goal = vectorize_goal('expand WENO fluid literature candidate coverage', ['independently reviewed synthesis'],
                          {'open_world': True}, root_component='literature')
    ledger = SearchLedger(goal, [DomainComponent('literature', 'WENO fluid methods', bounded=False)])
    coord = SwarmCoordinator(ledger, [AgentState('scout-a'), AgentState('scout-b')])
    if args.resume and (args.outdir / 'coordinator.json').exists():
        ledger = SearchLedger.load(args.outdir / 'ledger.json')
        migration = args.outdir / 'metadata_only_candidate_state_migration.json'
        if not migration.exists() and any('metadata collected' in item.notes for item in ledger.observations.values()):
            old_ledger = args.outdir / 'ledger_before_metadata_semantics_correction.json'
            if not old_ledger.exists():
                old_ledger.write_bytes((args.outdir / 'ledger.json').read_bytes())
            previous_statuses = collections.Counter(ledger.status.values())
            previous_observations = len(ledger.observations)
            ledger.status = {option_id: 'frontier' for option_id in ledger.options}
            ledger.observations.clear()
            ledger.obligation_evidence = {name: [] for name in ledger.goal.obligations}
            ledger.events.append({'kind': 'metadata_only_state_corrected',
                                  'previous_statuses': dict(previous_statuses),
                                  'previous_observations': previous_observations,
                                  'reason': 'old placeholder execution was not an eligibility or evidence review'})
            migration.write_text(json.dumps({'pre_correction_ledger': old_ledger.name,
                'previous_statuses': dict(previous_statuses), 'previous_observations': previous_observations,
                'restored_status': 'frontier', 'evidence_coverage': 0,
                'reason': 'metadata capture does not screen literature or validate evidence'},
                ensure_ascii=False, indent=2), encoding='utf-8')
        coord = SwarmCoordinator.load(args.outdir / 'coordinator.json', ledger)
    engine = SwarmSearchEngine(ledger, {},
        lambda o, g: Observation(False, [], 0.0, 'metadata only; eligibility and synthesis not reviewed'), coord,
        providers={'crossref': providers.crossref, 'openalex': providers.openalex,
                   'citations': providers.citations, 'backward': providers.backward},
        provider_map={'literature': ['crossref', 'openalex', 'citations', 'backward']},
        max_expansions=args.max_expansions, zero_yield_patience=20, expansion_only=True,
        max_steps=10000, max_rounds=5000)
    if args.resume_paused:
        for key, stat in coord.provider_stats.items():
            if stat.paused and not stat.exhausted:
                rid, pid = key.split('::', 1)
                coord.resume_provider(rid, pid)
    for pid in args.restart_route:
        key = coord._provider_key('literature', pid)
        coord.provider_cursors[key] = SearchCursor(pid)
        coord.provider_stats[key].exhausted = False
        coord.resume_provider('literature', pid)
    report = engine.run()
    (args.outdir / 'report.json').write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding='utf-8')
    ledger.save(args.outdir / 'ledger.json')
    coord.save(args.outdir / 'coordinator.json')
    providers.save()
    total_attempts = sum(item.attempts for item in coord.provider_stats.values())
    summary = {'baseline_records': len(baseline), 'new_metadata_candidates': len(providers.records),
               'query_variants': len(QUERIES), 'forward_citation_seed_dois': len(SEED_DOIS),
               'requests': len(providers.requests), 'request_errors': sum('error' in r for r in providers.requests),
               'expansions_this_run': engine.expansions, 'provider_expansions_total': total_attempts,
               'candidate_screen_steps': 0,
               'pending_candidate_frontier': sum(value == 'frontier' for value in ledger.status.values()),
               'stop_reason': report.stop_reason, 'expansion_stats': report.expansion_stats,
               'scope': 'WENO family candidates; fluid relevance requires screening',
               'literature_completeness': 'unproven',
               'retrieval_semantics': 'metadata-only expansion; candidates remain frontier and no eligibility or synthesis review is claimed',
               'previous_budget_sweep': 'invalid as literature saturation evidence: boundary executor returned fixed failure without network access'}
    (args.outdir / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
