"""Summarize saved retrieval evidence without reading full papers."""
import csv
import json
import math
import re
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from weno_provider_campaign import normalize_doi, title_key, QUERIES, SEED_DOIS


def request_total(request):
    value = request.get('total_results')
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def request_query(provider, request):
    if request.get('query'):
        return request['query']
    try:
        params = parse_qs(urlparse(request.get('url', '')).query)
    except ValueError:
        return None
    key = 'query.bibliographic' if provider == 'crossref' else 'search'
    return params.get(key, [None])[0]


def request_cursor(request):
    if request.get('cursor'):
        return request['cursor']
    try:
        return parse_qs(urlparse(request.get('url', '')).query).get('cursor', [None])[0]
    except ValueError:
        return None


def raw_total(request, root):
    total = request_total(request)
    if total is not None or not request.get('raw_file'):
        return total
    try:
        payload = json.loads((root / request['raw_file']).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return None
    if request.get('provider') == 'crossref':
        value = (payload.get('message') or {}).get('total-results')
    else:
        value = (payload.get('meta') or {}).get('count')
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def estimate_query_routes(provider, requests, coordinator, root, page_size=100):
    cursor = coordinator.get('provider_cursors', {}).get('literature::' + provider, {})
    states = cursor.get('metadata', {}).get('query_states', {})
    provider_requests = [r for r in requests if r.get('provider') == provider]
    seen = {request_query(provider, r) for r in provider_requests if request_query(provider, r)}
    latest = {}
    for request in provider_requests:
        query = request_query(provider, request)
        if 'error' not in request and query and raw_total(request, root) is not None:
            latest[query] = request
    confirmed = sum(bool(states.get(q, {}).get('exhausted')) for q in QUERIES)
    terminal = sum(bool(states.get(q, {}).get('done')) for q in QUERIES)
    known_remaining = []
    remaining_by_query = []
    unknown_active = []
    status_counts = Counter()
    route_status = []
    for query in QUERIES:
        state = states.get(query)
        if not state:
            status = 'missing_state'
        elif state.get('exhausted'):
            status = 'source_exhausted'
        elif state.get('truncated'):
            status = 'truncated_at_cap'
        elif state.get('done'):
            status = 'done_unproven'
        elif any(key in state for key in ('page', 'offset', 'token', 'seek_remaining')):
            status = 'active'
        else:
            status = 'state_without_cursor'
        status_counts[status] += 1
        route_status.append({'query': query, 'status': status})
        if status == 'source_exhausted':
            continue
        total = raw_total(latest[query], root) if query in latest else None
        if total is None:
            unknown_active.append(query)
            continue
        total_pages = math.ceil(total / page_size)
        if provider == 'openalex':
            total_pages = min(100, total_pages)
            next_page = int((state or {}).get('page', 1))
            used_pages = max(0, next_page - 1)
            remaining = max(0, total_pages - used_pages)
        else:
            state = state or {}
            token = state.get('token')
            if token:
                route_reqs = [r for r in provider_requests if request_query(provider, r) == query]
                token_page = None
                for i, req in enumerate(route_reqs):
                    if 'error' in req or not req.get('raw_file'):
                        continue
                    try:
                        raw = json.loads((root / req['raw_file']).read_text(encoding='utf-8'))
                    except (OSError, json.JSONDecodeError):
                        continue
                    next_token = (raw.get('message') or {}).get('next-cursor')
                    if next_token == token:
                        token_page = i
                if token_page is None:
                    unknown_active.append(query)
                    continue
                chain_start = max((i for i, r in enumerate(route_reqs[:token_page + 1])
                                   if request_cursor(r) == '*'), default=None)
                if chain_start is None:
                    unknown_active.append(query)
                    continue
                used_pages = sum('error' not in r and bool(r.get('raw_file'))
                                 for r in route_reqs[chain_start:token_page + 1])
                remaining = max(0, total_pages - used_pages)
            elif 'offset' in state or 'seek_remaining' in state:
                # Cursor migration must replay earlier pages to reconstruct the
                # opaque cursor, then continue through the result set.
                remaining = total_pages
            else:
                unknown_active.append(query)
                continue
        known_remaining.append(remaining)
        remaining_by_query.append({'query': query, 'pages': remaining, 'api_total': total})
    return {
        'queries': len(QUERIES), 'seen': len(seen), 'state_present': sum(q in states for q in QUERIES),
        'terminal': terminal, 'source_exhausted': confirmed,
        'status_counts': dict(status_counts), 'route_status': route_status,
        'active': len(QUERIES) - confirmed, 'known_remaining_pages': sum(known_remaining),
        'known_page_estimates': len(known_remaining), 'unknown_active': len(unknown_active),
        'unknown_query_names': unknown_active,
        'remaining_by_query': sorted(remaining_by_query, key=lambda item: item['pages'], reverse=True),
    }


def build_expansion_windows(history, query_list, window_size=20, candidate_records=None,
                            baseline_records=0, baseline_fluid_hints=0,
                            fluid_pattern=None, routes_exhausted_at_checkpoint=0):
    windows = []
    cumulative_new = 0
    cumulative_fluid_hints = baseline_fluid_hints
    candidate_position = 0
    database_providers = ('crossref', 'openalex')
    cumulative_queries = {provider: set() for provider in database_providers}
    cumulative_seeds = set()
    previous_complete_yield = None
    for start in range(0, len(history), window_size):
        items = history[start:start + window_size]
        per_provider = Counter()
        errors = Counter()
        duplicate_total = 0
        zero_yield = 0
        window_fluid_hints = 0
        new_routes = {provider: set() for provider in database_providers}
        seeds_in_window = set()
        backward_pending = None
        for event in items:
            provider = event.get('provider_id', 'unknown')
            gain = int(event.get('novel', 0) or 0)
            per_provider[provider] += gain
            if candidate_records is not None and gain:
                segment = candidate_records[candidate_position:candidate_position + gain]
                if len(segment) != gain:
                    raise ValueError('Expansion novel counts exceed the saved candidate catalog.')
                if any(row.get('provenance') != provider for row in segment):
                    raise ValueError('Candidate provenance does not align with chronological expansion events.')
                if fluid_pattern:
                    window_fluid_hints += sum(
                        bool(re.search(fluid_pattern, str(row.get('title') or ''), re.I))
                        for row in segment
                    )
                candidate_position += gain
            duplicate_total += int(event.get('duplicates', 0) or 0)
            if event.get('error'):
                errors[provider] += 1
            elif gain == 0:
                zero_yield += 1
            note = event.get('notes', '')
            match = re.search(r'(?:^|[; ])query=([^;]+)', note)
            if match and provider in cumulative_queries:
                query = match.group(1).strip()
                if query not in query_list:
                    continue
                new_routes[provider].add(query)
                cumulative_queries[provider].add(query)
            seed_match = re.search(r'\bseed\s+(\d+)/(\d+)', note, re.I)
            if seed_match:
                seeds_in_window.add(int(seed_match.group(1)))
            pending_match = re.search(r'\bpending=(\d+)', note)
            if pending_match and provider == 'backward':
                backward_pending = int(pending_match.group(1))
        cumulative_seeds.update(seeds_in_window)
        gain_total = sum(per_provider.values())
        cumulative_new += gain_total
        cumulative_fluid_hints += window_fluid_hints
        ordinal = len(windows) + 1
        complete_window = len(items) == window_size
        yield_delta_pct = None
        if complete_window and previous_complete_yield is not None and previous_complete_yield > 0:
            yield_delta_pct = round((gain_total / len(items) / previous_complete_yield - 1) * 100, 2)
        window = {
            'window': ordinal,
            'expansion_start': start + 1,
            'expansion_end': start + len(items),
            'expansions': len(items),
            'new_candidates': gain_total,
            'new_fluid_title_hints': window_fluid_hints,
            'new_per_expansion': round(gain_total / max(1, len(items)), 4),
            'complete_window': complete_window,
            'yield_change_vs_previous_complete_window_pct': yield_delta_pct,
            'zero_yield_calls': zero_yield,
            'zero_yield_rate_excluding_explicit_event_errors': round(
                zero_yield / max(1, len(items) - sum(errors.values())), 4),
            'errors': dict(errors),
            'duplicates': duplicate_total,
            'by_provider': dict(per_provider),
            'cumulative_new_candidates': cumulative_new,
            'cumulative_metadata_candidates': baseline_records + cumulative_new,
            'cumulative_fluid_title_hints': cumulative_fluid_hints,
            'abstract_screen_queue_proxy': [
                round(cumulative_fluid_hints * 0.55),
                round(cumulative_fluid_hints * 0.75),
            ],
            'new_query_routes': {key: sorted(value) for key, value in new_routes.items()},
            'cumulative_query_coverage': {key: len(value) for key, value in cumulative_queries.items()},
            'cumulative_database_routes_touched': sum(len(value) for value in cumulative_queries.values()),
            'database_route_denominator': len(query_list) * len(database_providers),
            'checkpoint_routes_exhausted': routes_exhausted_at_checkpoint,
            'citation_seeds_touched_this_window': sorted(seeds_in_window),
            'cumulative_citation_seeds_touched': len(cumulative_seeds),
            'backward_pending_last_observed': backward_pending,
            'query_denominator_per_provider': len(query_list),
        }
        windows.append(window)
        if complete_window:
            previous_complete_yield = window['new_per_expansion']
    if candidate_records is not None and candidate_position != len(candidate_records):
        raise ValueError('Saved candidate catalog contains records not represented by expansion novel counts.')
    return windows


def write_window_chart(windows, output_path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    plt.rcParams['font.sans-serif'] = ['Microsoft YaHei']
    plt.rcParams['axes.unicode_minus'] = False

    figure, (yield_axis, route_axis, progress_axis) = plt.subplots(
        3, 1, figsize=(12, 9), sharex=True, gridspec_kw={'height_ratios': [2, 1, 1]})
    indexes = [item['window'] for item in windows]
    gains = [item['new_candidates'] for item in windows]
    colors = ['#356f8a' if item['complete_window'] else '#d28a3f' for item in windows]
    yield_axis.bar(indexes, gains, color=colors, width=0.72)
    yield_axis.set_ylabel('新增去重候选（条）')
    yield_axis.set_title('WENO 检索边际收益与查询词覆盖')
    yield_axis.grid(axis='y', alpha=0.25)
    yield_axis.legend(handles=[Patch(facecolor='#356f8a', label='完整 20 事件窗'),
                               Patch(facecolor='#d28a3f', label='不足 20 事件的尾窗')],
                      loc='upper right', frameon=False)
    for item in windows:
        yield_axis.annotate(str(item['new_candidates']),
                            (item['window'], item['new_candidates']),
                            xytext=(0, 3), textcoords='offset points', ha='center', fontsize=8)
    cumulative_routes = [item['cumulative_database_routes_touched'] for item in windows]
    route_axis.step(indexes, cumulative_routes, where='mid', color='#4f7d57', linewidth=2)
    route_axis.scatter(indexes, cumulative_routes, color='#4f7d57', s=18)
    route_axis.set_ylabel(f'不同查询名\n累计触达 / {len(QUERIES) * 2}')
    route_axis.set_ylim(0, max(2, len(QUERIES) * 2 + 2))
    route_axis.set_xticks(indexes)
    route_axis.grid(axis='y', alpha=0.25)
    progress = [item['estimated_whole_task_progress_pct'] for item in windows]
    progress_low = [max(0, value - 10) for value in progress]
    progress_high = [min(100, value + 10) for value in progress]
    progress_axis.fill_between(indexes, progress_low, progress_high, color='#d28a3f', alpha=0.18,
                               label='主观估计区间 ±10 个百分点')
    progress_axis.plot(indexes, progress, color='#bd6b35', marker='o', linewidth=2,
                       label='阶段权重模型进度')
    progress_axis.set_ylabel('项目进度估计（%）')
    progress_axis.set_xlabel('分析窗口（按历史扩张日志顺序；每窗 20 条事件，不是真实运行轮次）')
    progress_axis.set_ylim(0, 60)
    progress_axis.set_xticks(indexes)
    progress_axis.grid(axis='y', alpha=0.25)
    progress_axis.legend(loc='upper left', frameon=False)
    figure.tight_layout()
    figure.savefig(output_path, dpi=160)
    plt.close(figure)


def build_task_scale_estimate(candidate_count, fluid_hint_count, curated_seed_count,
                              exhausted_routes, declared_routes, screened_count,
                              routes_touched=None, citation_seeds_touched=0,
                              vocabulary_coverage_estimate=0.30):
    routes_touched = declared_routes if routes_touched is None else routes_touched
    discovery_progress = (
        0.35 * routes_touched / max(1, declared_routes)
        + 0.35 * exhausted_routes / max(1, declared_routes)
        + 0.20 * citation_seeds_touched / 5
        + 0.10 * vocabulary_coverage_estimate
    )
    stages = [
        {'stage': '问题边界与研究地图', 'weight': 0.15, 'progress': 0.75,
         'confidence': 0.70, 'evidence': '已有 9 个搜索域、8 项研究义务和 51 篇代表文献的综述草稿；覆盖结构明确，但外延仍可扩展。'},
        {'stage': '开放式文献发现', 'weight': 0.30, 'progress': discovery_progress,
         'confidence': 0.45, 'evidence': f'查询词触达 {routes_touched}/{declared_routes}；来源确认耗尽 {exhausted_routes}/{declared_routes}；已触达前向引文种子 {citation_seeds_touched}/5。词汇覆盖按主观 30% 计。'},
        {'stage': '候选资格筛选', 'weight': 0.20,
         'progress': screened_count / max(1, candidate_count), 'confidence': 0.95,
         'evidence': f'{screened_count}/{candidate_count} 条当前去重候选已有正式资格筛选记录。'},
        {'stage': '全文证据提取与核验', 'weight': 0.20, 'progress': 0.05,
         'confidence': 0.25, 'evidence': f'早期综述包含 {curated_seed_count} 篇代表作的内容摘要，但没有完整候选集对应的全文提取和逐条核验台账。'},
        {'stage': '综合分析与最终写作', 'weight': 0.15, 'progress': 0.60,
         'confidence': 0.60, 'evidence': '已有一版发展脉络和方向总结；尚未基于新扩展语料完成去重筛选、证据更新和结论重审。'},
    ]
    weighted = sum(item['weight'] * item['progress'] for item in stages)
    progress_pct = round(weighted * 100)
    return {
        'method': '主观阶段权重估计，不是统计抽样或文献总体比例；权重反映任务投入结构，可调整。',
        'as_of': '2026-10-23',
        'scope_dimensions': {
            'research_domains_in_initial_map': 9,
            'research_obligations_in_initial_map': 8,
            'potential_domain_obligation_cells': 72,
            'cell_interpretation': '任务拆解规模提示，不是 72 项都必须有文献，也不是完成率分母。',
        },
        'stage_estimates': stages,
        'weighted_whole_task_progress': round(weighted, 4),
        'whole_task_progress_display': f'约 {progress_pct}%；主观估计区间约 {max(0, progress_pct - 10)}%–{min(100, progress_pct + 10)}%',
        'confidence_in_whole_task_progress_estimate': 0.45,
        'confidence_label': '中低；阶段权重、词汇覆盖和未检索范围的估计带有主观性',
        'confidence_semantics': 'AI 的主观自信度，不是经过历史任务校准的统计概率。',
        'subjective_literature_capture_range': [0.15, 0.40],
        'confidence_in_literature_capture_range': 0.20,
        'capture_range_warning': '极低置信度的规划判断，不是由已知总体分母计算的召回率；不可作为完整性声明。',
        'candidate_scale': {
            'deduplicated_metadata_candidates': candidate_count,
            'fluid_related_title_hints': fluid_hint_count,
            'existing_curated_representative_works': curated_seed_count,
            'estimated_in_scope_within_current_pool': [300, 700],
            'estimated_total_in_scope_corpus_for_planning': [500, 1500],
            'estimated_deep_read_anchor_papers': [80, 150],
            'planning_assumptions': [
                '假设 545 条标题提示中约 55%–75% 会进入摘要复筛，约得到 300–410 条；另为标题关键词漏检预留 0–250 条，因此当前池规划为约 300–700 条。',
                '假设未完成路线和额外索引源再补入约 200–800 条合格文献，因此完整语料规划范围取 500–1,500 条。',
                '精读范围按每个主要方法/应用分支抽取代表作，不要求对每篇候选都全文精读。',
            ],
            'confidence': 0.25,
            'warning': '标题规则会误判且搜索路线未闭合；区间用于规划筛选规模，不是论文数量审计结果。',
        },
        'remaining_effort_estimate': {
            'analyst_hours': [80, 200],
            'assumption': '一位研究者配合自动化完成约 2,000 条元数据筛选、80–150 篇关键全文核验、证据矩阵和综合写作；若要全文审查全部候选，工时将显著增加。',
            'confidence': 0.25,
        },
        'not_supported_by_current_data': [
            '全领域已检索文献的精确数量',
            '当前检索对全部合格文献的精确召回率',
            '一个有统计保证的饱和时间或预算',
        ],
    }


def add_window_task_estimates(windows, declared_routes, exhausted_routes,
                              screening_complete, expected_corpus=(500, 1500),
                              vocabulary_coverage_estimate=0.30):
    """Attach explicit per-analysis-window workload and progress estimates.

    These are planning estimates.  Route touch is treated as discovery progress
    only inside the declared protocol; it is never presented as domain recall.
    """
    for item in windows:
        known_pool = item['cumulative_metadata_candidates']
        route_touch = item['cumulative_database_routes_touched'] / max(1, declared_routes)
        citation_seed_touch = item['cumulative_citation_seeds_touched'] / 5
        route_closure = exhausted_routes / max(1, declared_routes)
        discovery_stage = (0.35 * route_touch + 0.35 * route_closure
                           + 0.20 * citation_seed_touch
                           + 0.10 * vocabulary_coverage_estimate)
        screening_progress = 1.0 if screening_complete else 0.0
        overall = (0.15 * 0.75 + 0.30 * discovery_stage
                   + 0.20 * screening_progress + 0.20 * 0.05 + 0.15 * 0.60)
        if item['new_per_expansion'] >= 1.0:
            marginal_status = 'positive'
            marginal_label = '正收益（每扩张≥1条）'
        elif item['new_per_expansion'] > 0:
            marginal_status = 'low_positive'
            marginal_label = '低正收益（0<每扩张<1）'
        else:
            marginal_status = 'zero'
            marginal_label = '零收益'
        screening_status = '已完成' if screening_complete else '未完成'
        item.update({
            'known_candidate_pool': known_pool,
            'projected_total_corpus_range': list(expected_corpus),
            'estimated_discovery_stage_progress': round(discovery_stage, 4),
            'estimated_whole_task_progress': round(overall, 4),
            'estimated_whole_task_progress_pct': round(overall * 100, 1),
            'estimated_whole_task_progress_interval_pct': [
                max(0, round(overall * 100 - 10, 1)),
                min(100, round(overall * 100 + 10, 1)),
            ],
            'estimate_confidence': 0.35 if item['cumulative_database_routes_touched'] < declared_routes else 0.45,
            'query_route_touch_ratio': round(route_touch, 4),
            'checkpoint_route_exhaustion_ratio': round(route_closure, 4),
            'citation_seed_touch_ratio': round(citation_seed_touch, 4),
            'vocabulary_coverage_estimate': vocabulary_coverage_estimate,
            'route_touch_criterion': f"{item['cumulative_database_routes_touched']}/{declared_routes} query routes touched",
            'route_exhaustion_criterion': f"{exhausted_routes}/{declared_routes} routes source-exhausted at checkpoint",
            'candidate_screening_criterion': screening_status,
            'marginal_yield_criterion': marginal_status,
            'marginal_yield_label': marginal_label,
            'window_criterion_summary': (
                f"触达 {item['cumulative_database_routes_touched']}/{declared_routes}；"
                f"来源耗尽 {exhausted_routes}/{declared_routes}；"
                f"候选筛选 {screening_status}；完整性判据未通过（引文队列未闭合）；{marginal_label}"
            ),
            'progress_estimate_semantics': '按阶段权重模型估算；路线耗尽率使用当前检查点并固定回填历史窗口，因缺少逐轮游标快照。不是文献召回率。',
        })
    return windows


def audit_request_accounting(requests, root):
    raw_checked = raw_matched = accounting_checked = accounting_matched = 0
    for request in requests:
        raw_file = request.get('raw_file')
        if 'error' in request or not raw_file:
            continue
        try:
            payload = json.loads((root / raw_file).read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            continue
        rows = None
        if isinstance(payload.get('results'), list):
            rows = payload['results']
        elif isinstance(payload.get('message'), dict) and isinstance(payload['message'].get('items'), list):
            rows = payload['message']['items']
        elif payload.get('id') or (isinstance(payload.get('message'), dict) and payload['message'].get('DOI')):
            rows = [payload]
        if rows is not None and request.get('returned') is not None:
            raw_checked += 1
            raw_matched += int(len(rows) == int(request['returned']))
        if all(request.get(key) is not None for key in ('returned', 'term_matched', 'filtered')):
            accounting_checked += 1
            skipped = int(request.get('pagination_replay_skipped', 0))
            row_balance = int(request['returned']) - skipped == int(request['term_matched']) + int(request['filtered'])
            candidate_balance = request.get('duplicates') is None or (
                int(request['term_matched']) == int(request.get('novel', 0)) + int(request['duplicates'])
            )
            accounting_matched += int(row_balance and candidate_balance)
    return {
        'raw_row_checks': raw_checked, 'raw_row_matches': raw_matched,
        'accounting_checks': accounting_checked, 'accounting_matches': accounting_matched,
    }


def summarize_request_window(requests, window_size=24):
    window = list(requests[-window_size:])
    successful = [request for request in window if not request.get('error')]
    observed_yield = [request for request in successful if request.get('novel') is not None]
    errors_by_status = Counter()
    for request in window:
        error = request.get('error')
        if error:
            match = re.search(r'HTTP Error (\d+)', str(error))
            errors_by_status[match.group(1) if match else 'other'] += 1

    providers = sorted({request.get('provider', 'unknown') for request in window})
    by_provider = {}
    for provider in providers:
        provider_requests = [request for request in window
                             if request.get('provider', 'unknown') == provider]
        provider_successes = [request for request in provider_requests if not request.get('error')]
        provider_yield = [request for request in provider_successes
                          if request.get('novel') is not None]
        by_provider[provider] = {
            'requests': len(provider_requests),
            'successful_requests': len(provider_successes),
            'observed_novel_candidates': sum(int(request.get('novel') or 0)
                                             for request in provider_yield),
            'zero_yield_successful_requests': sum(int(request.get('novel') or 0) == 0
                                                  for request in provider_yield),
            'duplicate_records': sum(int(request.get('duplicates') or 0)
                                     for request in provider_yield),
        }

    return {
        'request_count': len(window),
        'window_size': window_size,
        'complete_window': len(window) == window_size,
        'request_index_start': window[0].get('index') if window else None,
        'request_index_end': window[-1].get('index') if window else None,
        'successful_requests': len(successful),
        'failed_requests': len(window) - len(successful),
        'requests_with_observed_yield': len(observed_yield),
        'novel_candidates': sum(int(request.get('novel') or 0)
                                for request in observed_yield),
        'zero_yield_successful_requests': sum(int(request.get('novel') or 0) == 0
                                              for request in observed_yield),
        'duplicate_records': sum(int(request.get('duplicates') or 0)
                                 for request in observed_yield),
        'errors_by_status': dict(errors_by_status),
        'by_provider': by_provider,
    }


def build_refinement_gap_record(requests, window_size=24):
    latest = summarize_request_window(requests, window_size)
    previous = summarize_request_window(requests[:-window_size], window_size)
    return {
        'status': 'deferred',
        'recorded_as_of': '2026-10-23',
        'decision': '暂停精细化检索诊断；本记录不增加检索预算，也不启动新请求。',
        'window_semantics': '按 requests.json 中时间顺序的请求记录分组；不是虫群算法轮次或完整路线扫描周期。',
        'latest_window': latest,
        'previous_window': previous,
        'interpretation': (
            '最近窗口的新增量低于前一窗口，提示当前已触达路线的边际收益下降；'
            '窗口混合不同 Provider 和查询，且含一次 429，不能据此推断领域文献饱和或完整。'
        ),
        'open_gaps': [
            '按 Provider、查询词、分页游标拆分收益，并用完整路线扫描周期比较，而非混合请求窗口。',
            '核对 429 失败请求的精确查询与游标是否已恢复；失败不能计作零命中。',
            '对 2,000 条合并候选完成资格筛选，并记录纳入/排除理由及版本去重。',
            '检查固定词表和数据库边界之外的别名、相邻方法名及其他文献来源。',
        ],
    }


def main():
    root = Path('artifacts/weno_provider_campaign_2026-10-22')
    requests = json.loads((root / 'requests.json').read_text(encoding='utf-8'))
    records = json.loads((root / 'new_candidates.json').read_text(encoding='utf-8'))
    summary = json.loads((root / 'summary.json').read_text(encoding='utf-8'))
    baseline = json.loads(Path('artifacts/weno_research_live_2026-10-20-expanded/metadata_citation_catalog_run_full/catalog.json').read_text(encoding='utf-8'))
    coordinator = json.loads((root / 'coordinator.json').read_text(encoding='utf-8'))
    report = json.loads((root / 'report.json').read_text(encoding='utf-8'))
    with (root / 'request_yields.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        fields = ['index', 'provider', 'query', 'page', 'offset', 'http_status', 'returned',
                  'term_matched', 'filtered', 'duplicates', 'novel', 'seconds', 'error', 'url']
        writer = csv.DictWriter(stream, fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(requests)
    fluid_pattern = r'fluid|compressib|navier|euler|shallow.water|hydrodynam|aerodynam|multiphase|multicomponent|gas.dynamic|turbulen|shock|reacting|magnetohydro'
    candidates = []
    by_doi, by_title = {}, {}
    def add_candidate(row, origin):
        title = str(row.get('title') or '').strip()
        if not title:
            return
        doi = normalize_doi(row.get('doi') or row.get('url', ''))
        doi = doi if doi.startswith('10.') else ''
        title_signature = title_key(title)
        if (doi and doi in by_doi) or title_signature in by_title:
            return
        candidate = {
            'candidate_id': f'weno-{len(candidates) + 1:05d}', 'title': title,
            'authors': row.get('authors') or row.get('authors_raw') or row.get('author'),
            'year': row.get('year'), 'venue': row.get('venue'), 'doi': doi or None,
            'url': row.get('url') or (f'https://doi.org/{doi}' if doi else None),
            'origin': origin, 'scope_status': 'title_triage_only',
            'evidence_level': row.get('evidence_level', 'historical_candidate_unverified'),
            'fluid_title_hint': bool(re.search(fluid_pattern, title, re.I)),
        }
        candidates.append(candidate)
        by_title[title_signature] = candidate['candidate_id']
        if doi:
            by_doi[doi] = candidate['candidate_id']
    for row in baseline:
        add_candidate(row, '2026-10-20 historical catalog; bibliographic claims unverified')
    for row in records:
        add_candidate(row, row.get('provenance', 'provider'))
    (root / 'candidate_catalog.json').write_text(json.dumps(candidates, ensure_ascii=False, indent=2), encoding='utf-8')
    fluid = [r for r in candidates if r['fluid_title_hint']]
    recent = sorted([r for r in fluid if (r.get('year') or 0) >= 2024], key=lambda r: (-(r.get('year') or 0), r['title']))
    source_counts = Counter(r['provenance'] for r in records)
    route_coverage = {pid: estimate_query_routes(pid, requests, coordinator, root)
                      for pid in ('crossref', 'openalex')}
    status_names = {'active': '进行中', 'source_exhausted': '来源确认耗尽',
                    'done_unproven': '已停但未证实耗尽', 'truncated_at_cap': '达到上限',
                    'missing_state': '缺状态', 'state_without_cursor': '无游标状态'}
    route_status_text = {
        pid: '、'.join(f"{status_names.get(name, name)} {count}"
                       for name, count in sorted(item['status_counts'].items()))
        for pid, item in route_coverage.items()
    }
    history = coordinator.get('expansion_history', [])
    analysis_window_size = 20
    exhausted_routes = route_coverage['crossref']['source_exhausted'] + route_coverage['openalex']['source_exhausted']
    declared_routes = 2 * len(QUERIES)
    baseline_fluid_hints = sum(
        bool(re.search(fluid_pattern, str(row.get('title') or ''), re.I))
        for row in baseline
    )
    expansion_windows = build_expansion_windows(
        history, QUERIES, analysis_window_size, candidate_records=records,
        baseline_records=len(baseline), baseline_fluid_hints=baseline_fluid_hints,
        fluid_pattern=fluid_pattern, routes_exhausted_at_checkpoint=exhausted_routes)
    add_window_task_estimates(expansion_windows, declared_routes, exhausted_routes,
                              screening_complete=summary.get('candidate_screen_steps', 0)
                              >= len(candidates))
    window_fields = [
        'window', 'expansion_start', 'expansion_end', 'expansions', 'complete_window',
        'new_candidates', 'new_fluid_title_hints', 'new_per_expansion',
        'yield_change_vs_previous_complete_window_pct',
        'zero_yield_calls', 'zero_yield_rate_excluding_explicit_event_errors', 'duplicates', 'errors',
        'by_provider', 'cumulative_new_candidates', 'new_query_routes',
        'cumulative_query_coverage', 'cumulative_database_routes_touched',
        'database_route_denominator', 'citation_seeds_touched_this_window',
        'cumulative_citation_seeds_touched', 'backward_pending_last_observed',
        'checkpoint_routes_exhausted',
        'cumulative_metadata_candidates', 'cumulative_fluid_title_hints',
        'abstract_screen_queue_proxy',
        'query_route_touch_ratio', 'checkpoint_route_exhaustion_ratio',
        'citation_seed_touch_ratio', 'estimated_discovery_stage_progress',
        'estimated_whole_task_progress', 'estimated_whole_task_progress_pct',
        'estimated_whole_task_progress_interval_pct', 'estimate_confidence',
        'window_criterion_summary',
    ]
    with (root / 'expansion_window_trajectory.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=window_fields)
        writer.writeheader()
        for item in expansion_windows:
            writer.writerow({key: json.dumps(item.get(key), ensure_ascii=False)
                             if isinstance(item.get(key), (dict, list)) else item.get(key)
                             for key in window_fields})
    write_window_chart(expansion_windows, root / 'expansion_window_trajectory.png')
    citation_cursor = coordinator.get('provider_cursors', {}).get('literature::citations', {})
    citation_state = citation_cursor.get('metadata', {})
    citation_seeds = citation_state.get('seeds', [])
    citation_seed_states = citation_state.get('seed_states', {})
    citation_complete = sum(bool(citation_seed_states.get(seed, {}).get('exhausted')) for seed in citation_seeds)
    citation_partial = sum(seed in citation_seed_states and not citation_seed_states[seed].get('done')
                           for seed in citation_seeds)
    citation_unstarted = len(citation_seeds) - citation_complete - citation_partial - sum(
        bool(citation_seed_states.get(seed, {}).get('done')) and not citation_seed_states.get(seed, {}).get('exhausted')
        for seed in citation_seeds)
    backward_state = coordinator.get('provider_cursors', {}).get('literature::backward', {}).get('metadata', {})
    failed = sum('error' in r for r in requests)
    error_types = Counter()
    for request in requests:
        if 'error' in request:
            match = re.search(r'HTTP Error (\d+)', request['error'])
            error_types[match.group(1) if match else 'other'] += 1
    raw_success = sum('error' not in r and bool(r.get('raw_file')) for r in requests)
    request_audit = audit_request_accounting(requests, root)
    refinement_gap = build_refinement_gap_record(requests)
    refinement_errors_text = '、'.join(
        f"HTTP {status} {count} 次"
        for status, count in sorted(refinement_gap['latest_window']['errors_by_status'].items())
    ) or '无'
    ledger = json.loads((root / 'ledger.json').read_text(encoding='utf-8'))
    verified_evidence = sum(len(v) for v in ledger['obligation_evidence'].values())
    api_page_estimate = route_coverage['crossref']['known_remaining_pages'] + route_coverage['openalex']['known_remaining_pages']
    history_query_coverage = (expansion_windows[-1]['cumulative_query_coverage']
                              if expansion_windows else {'crossref': 0, 'openalex': 0})
    recent_yield = Counter()
    for item in history[-20:]:
        recent_yield[item['provider_id']] += item.get('novel', 0)
    recent_events = history[-100:]
    recent_window_offset = len(history) - len(recent_events)
    recent_100_windows = build_expansion_windows(recent_events, QUERIES, analysis_window_size)
    for item in recent_100_windows:
        item['expansion_start'] += recent_window_offset
        item['expansion_end'] += recent_window_offset
    recent_complete_windows = [item for item in recent_100_windows if item['complete_window']]
    citation_queue_pending = len(backward_state.get('queue', []))
    known_new_total = sum(int(item.get('novel', 0) or 0) for item in history)
    gates = [
        {'id': 'G1', 'criterion': '固定数据库查询名均有触达记录',
         'status': 'pass' if all(history_query_coverage.get(pid, 0) == len(QUERIES)
                                 for pid in ('crossref', 'openalex')) else 'partial',
         'evidence': f"扩张事件注记识别 Crossref {history_query_coverage.get('crossref', 0)}/{len(QUERIES)}、OpenAlex {history_query_coverage.get('openalex', 0)}/{len(QUERIES)} 个查询名；只证明词路曾被触达，不证明分页耗尽。"},
        {'id': 'G2', 'criterion': '固定数据库路线均到达来源确认耗尽或有证据的终态例外',
         'status': 'fail' if exhausted_routes < declared_routes else 'pass',
         'evidence': f"{exhausted_routes}/{declared_routes} 条路线明确报告来源耗尽；Crossref 状态：{route_status_text['crossref']}；OpenAlex 状态：{route_status_text['openalex']}。"},
        {'id': 'G3', 'criterion': '请求级抓取完整，失败游标恢复已核销',
         'status': 'partial' if failed else 'pass',
         'evidence': f"{len(requests)} 次请求中 {raw_success} 次有成功原始响应；{failed} 次失败（{dict(error_types)}）仍需关联同游标的后续恢复记录。"},
        {'id': 'G4', 'criterion': '原始行数与分页数量账本一致',
         'status': 'pass' if (request_audit['raw_row_checks'] == request_audit['raw_row_matches']
                              and request_audit['accounting_checks'] == request_audit['accounting_matches']) else 'partial',
         'evidence': f"原始行数相符 {request_audit['raw_row_matches']}/{request_audit['raw_row_checks']}；数量账本相符 {request_audit['accounting_matches']}/{request_audit['accounting_checks']}。仅覆盖具备可审计字段的请求。"},
        {'id': 'G5', 'criterion': '全部候选均有范围决定和排除理由',
         'status': 'fail' if summary.get('candidate_screen_steps', 0) < summary.get('pending_candidate_frontier', 0) else 'pass',
         'evidence': f"已完成 {summary.get('candidate_screen_steps', 0)} 次候选筛选；仍有 {summary.get('pending_candidate_frontier', 0)} 条候选在待筛队列。"},
        {'id': 'G6', 'criterion': '前向与后向引文扩张队列闭合',
         'status': 'fail' if citation_complete < len(citation_seeds) or citation_queue_pending else 'pass',
         'evidence': f"前向引文种子耗尽 {citation_complete}/{len(citation_seeds)}；后向队列尚有 {citation_queue_pending} 个节点。"},
        {'id': 'G7', 'criterion': '在完整路线扫描周期后检验边际收益收敛',
         'status': 'not_assessed',
         'evidence': '当前窗口是每 20 条异质 Provider 扩张的固定分块，不是遍历所有活跃路线的完整扫描周期，不能用来检验饱和。'},
        {'id': 'G8', 'criterion': '开放领域的词汇和数据库边界有可验证覆盖',
         'status': 'not_testable',
         'evidence': '主题边界开放；现有日志不能证明同义词表或文献来源全集已穷尽。'},
    ]
    task_scale = build_task_scale_estimate(
        candidate_count=len(candidates), fluid_hint_count=len(fluid), curated_seed_count=51,
        exhausted_routes=exhausted_routes, declared_routes=declared_routes,
        screened_count=summary.get('candidate_screen_steps', 0),
        routes_touched=history_query_coverage.get('crossref', 0)
        + history_query_coverage.get('openalex', 0),
        citation_seeds_touched=(expansion_windows[-1]['cumulative_citation_seeds_touched']
                                if expansion_windows else 0))
    metrics = {
        'as_of': '2026-10-23',
        'campaign_checkpoint_as_of': '2026-10-22',
        'history_kind': 'chronological expansion event log; run_id and per-run cursor snapshots are absent',
        'expansion_events': len(history),
        'window_size': analysis_window_size,
        'window_semantics': 'analysis windows reconstructed from the ordered event log; not actual execution rounds',
        'candidate_gain_field': 'novel only; new_discoveries is not added to avoid double counting',
        'candidate_gain_sum': known_new_total,
        'summary_new_metadata_candidates': len(records),
        'candidate_gain_matches_summary': known_new_total == len(records),
        'windows': expansion_windows,
        'recent_100_event_windows': recent_100_windows,
        'checkpoint': {
            'declared_database_routes': declared_routes,
            'routes_exhausted': exhausted_routes,
            'routes_exhausted_ratio': round(exhausted_routes / max(1, declared_routes), 4),
            'crossref_route_status': route_coverage['crossref']['status_counts'],
            'openalex_route_status': route_coverage['openalex']['status_counts'],
            'forward_citation_seeds_exhausted': citation_complete,
            'forward_citation_seed_count': len(citation_seeds),
            'backward_pending_nodes': citation_queue_pending,
            'request_count': len(requests),
            'successful_raw_requests': raw_success,
            'failed_requests': failed,
            'candidate_screen_steps': summary.get('candidate_screen_steps', 0),
            'pending_candidates': summary.get('pending_candidate_frontier', 0),
        },
        'deferred_refinement_gap': refinement_gap,
        'completeness_gates': gates,
        'task_scale_estimate': task_scale,
        'overall_domain_completeness_percent': None,
        'overall_domain_completeness_reason': '该开放领域没有已知有限分母；操作性指标不是领域完整率。',
        'api_total_based_page_estimate': api_page_estimate,
        'api_page_estimate_interpretation': 'Unvalidated provider-result pagination workload only; excluded from completeness and saturation metrics.',
    }
    (root / 'completeness_saturation_metrics.json').write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# WENO 文献检索审计报告', '',
             '评估日期：2026-10-23；检索检查点：2026-10-22。本文区分“来源页抓取成功”“固定检索协议覆盖”和“开放领域文献完整性”。', '',
             '## 当前进度', '',
             f"- 历史候选目录：{summary['baseline_records']} 条（未逐条核验）；本轮新增候选：{len(records)} 条；DOI/标题去重后的合并目录：{len(candidates)} 条。",
             f"- 累计 Provider 扩张：{summary.get('provider_expansions_total', '未知')} 次；最近一轮预算：{summary.get('expansions_this_run', '未知')} 次，停止原因：`{summary['stop_reason']}`。",
             f"- HTTP 请求：{len(requests)} 次；成功并保存原始响应：{raw_success} 次；失败：{failed} 次（成功率 {raw_success / max(1, len(requests)):.1%}）。",
             f"- 固定检索词表：{len(QUERIES)} 组，分别投向 Crossref 和 OpenAlex，共 {2 * len(QUERIES)} 个关键词/数据库路线。",
             f"- 合并目录中标题含流体相关词的候选：{len(fluid)} 条；其中年份不早于 2024 年的 {len(recent)} 条。仅为标题初筛。",
             f"- 本轮扩展候选正式资格筛选：0/{len(candidates)} 条；扩展账本中新抽取的义务证据：{verified_evidence} 条。10 月 18 日的初版研究地图曾用 51 篇代表作覆盖 8 项义务，但那不等于新语料已筛选。", '',
             '## 暂缓的精细化搜索 gap', '',
             f"- 状态：**暂缓**。以下是最近两个各 {refinement_gap['latest_window']['window_size']} 次请求窗口，不是虫群轮次或完整路线扫描周期。",
             f"- 最近窗口（请求 {refinement_gap['latest_window']['request_index_start']}–{refinement_gap['latest_window']['request_index_end']}）：新增 {refinement_gap['latest_window']['novel_candidates']} 条；成功请求零新增 {refinement_gap['latest_window']['zero_yield_successful_requests']}/{refinement_gap['latest_window']['successful_requests']}；重复记录 {refinement_gap['latest_window']['duplicate_records']} 条；失败 {refinement_gap['latest_window']['failed_requests']} 次（{refinement_errors_text}）。",
             f"- 前一窗口：新增 {refinement_gap['previous_window']['novel_candidates']} 条；成功请求零新增 {refinement_gap['previous_window']['zero_yield_successful_requests']}/{refinement_gap['previous_window']['successful_requests']}；重复记录 {refinement_gap['previous_window']['duplicate_records']} 条。",
             '- 解释：这是固定路线局部边际收益下降的信号，不是领域饱和证据。失败请求、混合查询窗口、未完成的 2,000 条候选筛选和未穷尽的引文/数据库路线仍构成 gap。',
             '- 暂存待办：按 Provider/查询词/游标拆分收益；核对 429 的游标恢复；筛选候选并检查未覆盖别名和来源。', '',
             '## 逐轮任务规模与进度估计', '',
             f"**截至本检查点，我估计整个综述任务完成约 {task_scale['weighted_whole_task_progress']:.1%}，主观误差范围约 {task_scale['whole_task_progress_display'].split('；')[1].replace('主观估计区间约 ', '')}；对此估计的自信度为 {task_scale['confidence_in_whole_task_progress_estimate']:.0%}。**这里的“轮”按日志顺序每 20 条 Provider 扩张事件重建，共 {len(expansion_windows)} 轮；日志没有真实 run_id，所以它们是分析轮次。新增数和候选池是日志计数，标题提示数由候选插入顺序与逐事件 `novel` 数量核对后重建。", '',
             '每轮任务规模用“累计去重元数据池”表示；标题规则提示只是流体相关线索。摘要待筛规模按标题提示数的 55%–75%估算，供工作量规划使用。表中的任务进度按下方评分规则计算，路线耗尽率使用 2026-10-22 检查点并固定回填到各分析轮，因为缺少逐轮游标快照。整体规划语料暂估 500–1,500 篇（置信度 25%），关键全文精读 80–150 篇；这属于资源估算，不是本轮检索的已证文献规模。', '',
             '| 轮次 / 事件 | 本轮新增 / 累计候选池 | 本轮新增 / 累计标题提示 | 预计摘要待筛队列 | 新增 / 累计触达词路 | 边际收益 | 项目进度估计 / 自信度 | 本轮判据 |',
             '| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |']
    for item in expansion_windows:
        confidence_pct = item['estimate_confidence'] * 100
        progress = item['estimated_whole_task_progress_pct']
        lower, upper = item['estimated_whole_task_progress_interval_pct']
        hint_count = f"{item['new_fluid_title_hints']} / {item['cumulative_fluid_title_hints']}"
        queue = item['abstract_screen_queue_proxy']
        criterion = item['window_criterion_summary']
        lines.append(
            f"| {item['window']}（{item['expansion_start']}–{item['expansion_end']}） | "
            f"+{item['new_candidates']} / {item['cumulative_metadata_candidates']} | "
            f"{hint_count} | {queue[0]}–{queue[1]} 条 | "
            f"+{len(item['new_query_routes']['crossref']) + len(item['new_query_routes']['openalex'])} / {item['cumulative_database_routes_touched']}/{declared_routes} | "
            f"{item['new_per_expansion']:.2f} 条/扩张，{item['marginal_yield_label']} | "
            f"{progress:.1f}%（估计区间 {lower:.1f}–{upper:.1f}%，自信度 {confidence_pct:.0f}%） | {criterion} |"
        )
    lines += ['',
              '**进度评分判据**：总分 = 搜索域拆解 15%×75% + 文献发现 30%×发现阶段分 + 候选筛选 20%×筛选进度 + 全文证据 20%×5% + 综合写作 15%×60%。发现阶段分 = 35%×查询词触达率 + 35%×来源确认耗尽率 + 20%×前向引文种子触达率 + 10%×词汇边界覆盖主观估值（当前暂取 30%）。当前候选筛选进度为 0/2,000；来源确认耗尽为 6/78；引文种子触达数按扩张日志逐轮累计。',
              '“每轮边际收益”按本轮 `novel` 新增数 / 扩张事件数计算：≥1 条/扩张为正收益，0–1 为低正收益，0 为零收益。项目进度估计的误差带暂设 ±10 个百分点；AI 自信度是主观判断，未经历史项目校准。查询路线触达达 78/78 只通过“查询名已触达”判据，不能通过“分页已耗尽”判据。', '',
             '## 路线覆盖与剩余工作', '',
             '| 来源 | 请求日志标记查询名 | 检查点有状态 | 状态分类 | 明确报告耗尽 | 未校验 API 页数估算 |',
             '| --- | ---: | ---: | --- | ---: | ---: |']
    for pid, label in [('crossref', 'Crossref'), ('openalex', 'OpenAlex')]:
        item = route_coverage[pid]
        lines.append(f"| {label} | {item['seen']}/{len(QUERIES)} | {item['state_present']}/{len(QUERIES)} | {route_status_text[pid]} | {item['source_exhausted']}/{len(QUERIES)} | {item['known_remaining_pages']:,}（{item['known_page_estimates']} 条可估） |")
    lines += ['',
              f"当前声明的 {declared_routes} 条关键词/数据库路线中，只有 {exhausted_routes} 条（{exhausted_routes / declared_routes:.1%}）在检查点明确报告来源耗尽。",
              f"扩张事件记录和 HTTP 请求日志都能识别两库各 {len(QUERIES)}/{len(QUERIES)} 个查询名；这表示每条词路至少被触达，不表示分页完成。“进行中”“达到上限”和“已停但未证实耗尽”均不能算来源耗尽。",
              f"API 总结果数机械换算的剩余页数为 {api_page_estimate:,} 页，只是未经校验的 Provider 请求工作量估计；它包含宽泛相关性检索的大量无关记录，并且受 API 深度/分页行为影响，不作为 WENO 文献数、预算轮数或完整率。",
              '请求日志和当前游标可以显示固定词表的推进状况，但历史数据没有每个真实运行轮次的游标快照，所以不能回造逐轮路线闭合曲线。逐 20 个扩张事件的可复建覆盖仅表示累计触达的不同查询名。', '',
              '### 引用扩张', '',
              f"- 前向被引：5 个核心 DOI 种子已解析；其中 {citation_complete} 个游标明确耗尽，{citation_partial} 个仍在分页，{citation_unstarted} 个尚未开始遍历。",
              f"- 后向参考文献：已访问 {len(backward_state.get('seen', []))} 个节点，队列仍有 {len(backward_state.get('queue', []))} 个待访问节点；路线因连续零新增暂停，不是耗尽。", '',
              '## 多轮边际收益与覆盖轨迹', '',
              f"共 {len(history)} 条历史扩张事件，按固定 {analysis_window_size} 条切成 {sum(item['complete_window'] for item in expansion_windows)} 个完整分析窗和 {sum(not item['complete_window'] for item in expansion_windows)} 个尾窗。它们不是实际运行轮次。每窗新增按事件中的 `novel` 计数，不将 `new_discoveries` 再相加。", '',
              '![每 20 条扩张事件的边际新增、查询名触达和任务进度估计](expansion_window_trajectory.png)', '',
              f"| 分析窗 | 事件序号 | 扩张数 | 新候选 | 每次扩张新增 | 较前一完整窗变化 | 累计新候选 | 累计触达数据库路线 / {declared_routes} | 零新增事件 |",
              '| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for item in expansion_windows:
        delta = '—' if item['yield_change_vs_previous_complete_window_pct'] is None else f"{item['yield_change_vs_previous_complete_window_pct']:+.1f}%"
        lines.append(f"| {item['window']} | {item['expansion_start']}–{item['expansion_end']} | {item['expansions']} | {item['new_candidates']} | {item['new_per_expansion']:.2f} | {delta} | {item['cumulative_new_candidates']} | {item['cumulative_database_routes_touched']}/{declared_routes} | {item['zero_yield_calls']} |")
    lines += ['',
              '最近 100 条事件对应的最近 5 个完整分析窗：' + '；'.join(
                  f"窗 {item['window']}（事件 {item['expansion_start']}–{item['expansion_end']}）：{item['new_candidates']} 条、{item['new_per_expansion']:.2f} 条/扩张"
                  for item in recent_complete_windows) + '。',
              f"最近 20 条事件按来源新增：{dict(recent_yield)}，共 {sum(recent_yield.values())} 条。最近完整窗口为 {recent_complete_windows[-1]['new_candidates']} 条、{recent_complete_windows[-1]['new_per_expansion']:.2f} 条/扩张，较前一完整窗变化 {recent_complete_windows[-1]['yield_change_vs_previous_complete_window_pct']:+.1f}%；它仍有正收益，且窗口间波动明显，不能据此判定饱和。零新增事件是扩张日志中的 `novel=0`，因日志未按事件关联 HTTP 失败，不能把它解释为可靠的成功零命中。", '',
              '### 来源累计统计', '',
              '| 来源 | Provider 调用 | 检查记录 | 命中方法词 | 过滤 | 新候选 | 重复候选 | 请求错误 |',
              '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    stats = report.get('expansion_stats', {})
    for key, value in stats.items():
        lines.append(f"| {key} | {value.get('attempts', 0)} | {value.get('examined', 0)} | {value.get('matched', 0)} | {value.get('filtered', 0)} | {value.get('novel', 0)} | {value.get('duplicates', 0)} | {value.get('errors', 0)} |")
    lines += ['', '来源首发现计数（不表示跨来源独立验证）：' + str(dict(source_counts)), '',
              '## AI 对任务规模和进度的估计', '',
              f"**整体任务进度估计：{task_scale['whole_task_progress_display']}；我对这个估计本身的置信度：{task_scale['confidence_in_whole_task_progress_estimate']:.0%}（中低）。**这是按工作阶段和投入权重估算的项目进度，不是“已找到全领域文献的百分比”；这里的置信度是 AI 自评，不是经历史任务校准的统计概率。",
              '阶段权重是规划假设，五项合计 100%；改变权重会改变总进度。各阶段完成度及我对阶段估值的把握如下：', '',
              '| 阶段 | 权重 | 估计进度 | 估值置信度 | 依据 |', '| --- | ---: | ---: | ---: | --- |']
    for stage in task_scale['stage_estimates']:
        lines.append(f"| {stage['stage']} | {stage['weight']:.0%} | {stage['progress']:.0%} | {stage['confidence']:.0%} | {stage['evidence']} |")
    lines += ['',
              f"- 我对“当前找到的语料占最终流体力学相关文献多少”的主观估计是 **15%–40%**，但置信度只有 **20%**。这是低置信度规划判断，不能当召回率或完整性声明；现有数据没有全体合格文献的分母。",
              f"- 规模估计：当前去重元数据 {len(candidates):,} 条，其中标题规则标出流体相关提示 {len(fluid):,} 条；早期另有 {51} 篇代表作综述目录，和当前目录的重叠数没有可靠记录。仅作资源规划，我估计当前 2,000 条池内可能有约 300–700 条值得摘要筛选，最终更完整语料可能在 500–1,500 篇量级，需精读约 80–150 篇关键论文。当前池估计假设 545 条标题提示中 55%–75% 进入摘要复筛，再为标题规则漏检留出最多 250 条；完整语料范围再假设未完成路线和额外来源补入 200–800 篇。以上假设置信度约 25%，不是测得数量。",
              '- 剩余投入的粗略量级：单人配合自动化约 80–200 小时，置信度约 25%。主要工作不是继续增加检索预算本身，而是完成候选筛选、关键全文核验、证据矩阵和基于证据的综合更新。',
              '- 规模估计的稳健性：当前已知至少有 2,000 条元数据要处理，所以“不是几十篇的小型综述”把握高；最终相关文献究竟是数百还是上千，现有证据无法可靠区分。', '',
              '## 饱和度和完整性判据', '',
              '**当前结论：只能证明固定词表已被触达，不能证明固定路线已穷尽；候选审查和引文扩张未闭合，开放领域完整性不可量化。**', '',
              f"- 预算：累计 {summary.get('provider_expansions_total', '未知')} 次扩张；当前轮 {summary.get('expansions_this_run', '未知')} 次预算已耗尽。",
              f"- 数据库路线：查询名触达 {declared_routes}/{declared_routes}；明确耗尽 {exhausted_routes}/{declared_routes}。触达率不能替代路线分页闭合率。",
              f"- 引用扩张：前向被引仅 {citation_complete}/{len(citation_seeds)} 个种子耗尽；后向仍有 {len(backward_state.get('queue', []))} 个节点排队。",
              '- 目前没有合格的“WENO 全领域完整率 = x%”判据：领域是开放集，未知同义词、未索引文献及未纳入数据库没有可观测的有限分母。78 条词路即使全闭合，也只证明这份预先声明的协议执行完毕。',
              '- 可以审计的是操作性闭合。下表将其拆成可验证门槛；不得把 6/78 的路线耗尽率、候选数或 API 总页数解释为领域完整度。', '',
              '| 门槛 | 当前状态 | 证据与含义 |', '| --- | --- | --- |']
    for gate in gates:
        status_labels = {'pass': '通过', 'partial': '部分通过', 'fail': '未通过',
                         'not_assessed': '未评估', 'not_testable': '不可检验'}
        lines.append(f"| {gate['id']} {gate['criterion']} | **{status_labels.get(gate['status'], gate['status'])}** | {gate['evidence']} |")
    lines += ['',
              '**可执行的停止规则**：先要求 78 条固定路线全部处于“源确认耗尽”或有证据的“已截断/无法访问”终态；所有失败游标均重试或明确列为未完成；前向种子和后向引用队列闭合；全部候选有纳入/排除决定及理由。之后再运行至少 3 个完整路线扫描周期，按“新增且符合流体力学范围的去重文献”统计；连续 3 周期低于预先登记的阈值，才能称为“在该协议和阈值下操作性饱和”。这仍不是全领域穷尽证明。', '',
              '## 单次搜索结果完整性判定', '',
              '每次扩张按四项记录：请求成功及原始响应留存、页内 returned/matched/filtered/duplicates 数量自洽、游标是否推进、结果是否进入全局 DOI/标题去重目录。只有 HTTP 成功且 raw 文件存在，才能判为“该页抓取完整”；完整页不代表整个查询路线耗尽。',
              f"累计 {raw_success}/{len(requests)} 次请求有成功响应及原始文件（{raw_success / max(1, len(requests)):.1%}）；失败状态码为 {dict(error_types)}，需与后续同游标成功重试记录配对后才能销项。", '',
              f"逐请求一致性复核：原始 JSON 与日志 returned 数量相符 {request_audit['raw_row_matches']}/{request_audit['raw_row_checks']}；returned - replay_skipped = matched + filtered 且 matched = novel + duplicates 的可检记录相符 {request_audit['accounting_matches']}/{request_audit['accounting_checks']}。这表示已审计子集自洽，不代表未审计项也完整。", '',
              '### 判据依据', '',
              '检索报告格式参考 PRISMA-S：逐项报告数据库/平台、完整检索式、检索日期、限制条件和更新过程，以便复现；PRISMA-S 是检索报告规范，不是证明领域文献已穷尽的统计检验。Rethlefsen ML et al. *PRISMA-S: an extension to the PRISMA Statement for Reporting Literature Searches in Systematic Reviews*. J Med Libr Assoc. 2021;109(2):174–200. DOI: 10.5195/jmla.2021.962。', '',
              '## 其他限制', '',
              '- Crossref 使用游标分页；OpenAlex 因匿名游标请求 401 改用基础分页，单查询存在 10,000 条深度上限。',
              '- 另有 1 次 OpenAlex 429 限流；请求失败必须重试，不能作为相关性为零的证据。',
              '- 检索覆盖包括一般 WENO、HWENO、CWENO、TENO 等候选；标题关键词过滤可能漏掉未使用这些名称的论文。',
              '- 适配器不读取全文。候选尚未完成元数据资格筛选、版本合并和流体力学相关性判定。',
              '- 旧元数据占位执行曾把候选误标为拒绝；原账本已备份，当前账本已恢复候选为 frontier。', '',
              '## 近期流体相关标题候选', '', '仅标题初筛，DOI 和出版信息仍需逐条核查。', '']
    for r in recent:
        lines.append(f"- {r.get('year')}: {r['title']}。DOI：`{r.get('doi') or '未提供'}`。来源：{r['origin']}。")
    (root / 'RETRIEVAL_AUDIT.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps({'new_candidates': len(records), 'merged_candidates': len(candidates),
                      'fluid_title_triage': len(fluid), 'recent_fluid_candidates': len(recent),
                      'last_20_expansion_yield': dict(recent_yield),
                      'analysis_windows': len(expansion_windows),
                      'candidate_gain_sum': known_new_total,
                      'candidate_gain_matches_summary': known_new_total == len(records),
                      'routes_exhausted': exhausted_routes, 'declared_routes': declared_routes,
                      'page_estimate_unvalidated': api_page_estimate,
                      'sources': dict(source_counts)}))


if __name__ == '__main__':
    main()
