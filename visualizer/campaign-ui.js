// Campaign controller. The canvas renderer lives in app.js; both use the same frames.
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeUrl = value => { try { const u = new URL(value); return ['http:','https:'].includes(u.protocol) ? u.href : '#'; } catch { return '#'; } };
const decisionLabel = {relevant:'相关复核',irrelevant:'已排除',uncertain:'不确定 / 受阻',pending:'待读取'};
const hostStageLabel = {
  running: '连续推进中', weekly_budget_paused: '周额度暂停 · 可从检查点恢复',
  quota_unavailable: '等待额度读数', checkpoint_saved: '检查点已保存 · 可继续',
  host_interrupted: '宿主交接中断 · 可恢复', host_actions_pending: '等待宿主回填',
  time_slice_exhausted: '内核时间片交接', frontier_review_required: '前沿待补查',
  boundary_audit_pending: '低收益窗口已达标 · 待独立复查', boundary_yield_verified: '边界复查通过 · 已完成',
  paused_by_user: '用户暂停', shared_search_pending: '等待共享搜索回填',
};
const laneLabel = {outer: '外层检索', inner: '内层补查', oldest: '积压补查', read: '证据复核', expand: '邻域展开'};
let campaign = null, sourceRows = [], liveEvents = null;
let actionRows = [], controlBusy = false;
let loadSeq = 0, activeLoadAbort = null;
let traceFrames = null, traceLength = -1, activeTraceTick = null;
let queryReplayFrames = null, queryReplayLength = -1, queryReplayIndex = new Map(), renderedQueryFeedback = null;
$('traceTicks').onclick = event => {
  const tick = event.target.closest('[data-frame]');
  if (!tick) return;
  state.playing = false;
  state.cursor = Number(tick.dataset.frame);
  renderFrame();
};

function showError(error) { $('errorBox').hidden = !error; $('errorBox').textContent = error ? String(error.message || error) : ''; }
async function api(url, payload, signal) {
  const options = payload === undefined ? {signal} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal};
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}
function setMode(mode) {
  state.mode=mode;
  const label = mode === 'real' ? '真实搜索' : mode === 'demo' ? '合成演示 · 非研究结果' : mode === 'fixture' ? '离线夹具' : '外部导入 · 来源未验证';
  $('modeLabel').textContent = label; $('modeLabel').classList.toggle('mode-demo', mode !== 'real');
  $('connectionLabel').textContent = label;
}
function updateUI(frame) {
  $('roundStat').textContent = frame.epoch ? `E ${frame.epoch}` : `R ${frame.round || 0}`;
  $('stepStat').textContent = String(frame.step || 0);
  $('coverageStat').textContent = `${Math.round((frame.coverage || 0)*100)}%`;
  $('coverageLabel').textContent = frame.traversal ? '已发现图访问比例' : '义务覆盖';
  $('fieldLegend').innerHTML = frame.traversal ? '<span class="legend-line cyan"></span>已访问 <span class="legend-line yellow"></span>待访 <span class="legend-line violet"></span>方向转移' : '<span class="legend-line cyan"></span>主题证据核验 <span class="legend-line yellow"></span>前沿候选';
  $('layoutLabel').textContent = frame.traversal ? '原点 D0 · 按关系跳数分层' : '真实状态 · 布局坐标非语义距离';
  $('pheromoneStat').textContent = Object.keys(frame.pheromone).filter(k=>frame.pheromone[k]>0).length;
  $('frontierStat').textContent = frame.frontier || 0; $('bridgeStat').textContent = frame.traversal?.inner_gaps ?? (frame.bridges || 0);
  $('bridgeStat').previousElementSibling.textContent = frame.traversal ? '内层待访' : '桥接边';
  $('pheromoneStat').previousElementSibling.textContent = frame.traversal ? '信息素抑制点' : '信息素节点';
  $('boundaryStat').previousElementSibling.textContent = frame.traversal ? '当前图待访' : '未知边界';
  $('boundaryStat').textContent = `${Math.round((frame.traversal ? (frame.traversal.discovered-frame.traversal.visited)/frame.traversal.discovered : frame.unknown_boundary || 0)*100)}%`;
  $('canvasStatus').textContent = frame.kind || '等待事件';
  $('timelineLabel').textContent = `事件 ${state.frames.length ? state.cursor+1 : 0} / ${state.frames.length}`;
  $('timeLabel').textContent = frame.timestamp ? new Date(frame.timestamp).toLocaleTimeString() : '无时间记录';
  const agents = frame.agents;
  $('entityCount').textContent = `${agents.length} 程序个体`;
  $('agentList').innerHTML = agents.map(a=>`<div class="agent-row ${a.agent_id===state.selectedAgent?'active':''}" data-agent="${esc(a.agent_id)}" role="button" tabindex="0"><span class="role-dot" style="background:${colorFor(a)}"></span><div><strong>${esc(a.agent_id)}</strong><small>${esc(a.role)} · ${esc(a.status)}</small></div><b>${Math.round((a.energy||0)*100)}%</b></div>`).join('');
  document.querySelectorAll('.agent-row').forEach(el=>{const select=()=>{state.selectedAgent=el.dataset.agent;renderFrame();};el.onclick=select;el.onkeydown=e=>{if(e.key==='Enter')select();};});
  const selected = agents.find(a=>a.agent_id===state.selectedAgent) || agents[0];
  $('selectedId').textContent = `SWARM / ${agents.length}`;
  $('selectedRole').textContent = selected?.role || '无'; $('selectedAgent').textContent = selected?.agent_id || '无';
  const names = new Map(frame.nodes.map(node => [node.id, node.title]));
  $('selectedAction').textContent = frame.traversal && selected ? `完成位置 ${names.get(selected.current_node) || '原点'}${selected.target_node ? ' · 等待目标 ' + (names.get(selected.target_node) || selected.target_node) : ''}` : selected?.status || '等待状态';
  $('energyBar').style.width = `${Math.round((selected?.energy || 0)*100)}%`;
  $('energyValue').textContent = Number(selected?.energy || 0).toFixed(2);
  $('memoryValue').textContent = selected?.local_memory_count || 0;
  $('visitValue').textContent = selected?.visits || 0; $('discoverValue').textContent = selected?.discoveries || 0;
  $('entityOrb').style.background = colorFor(selected);
  $('eventList').innerHTML = state.frames.slice(Math.max(0,state.cursor-4),state.cursor+1).reverse().map(e=>`<div class="event-item"><i></i><div><strong>${esc(e.agent_id||e.provider_id||'kernel')} · ${esc(e.kind)}</strong><small>${esc(e.reason||e.query||e.stop_reason||'状态已记录')}</small></div><time>#${esc(e.seq)}</time></div>`).join('');
  $('nodeOverlay').innerHTML = frame.nodes.map(n=>`<button class="node-hit ${n.id===state.selectedPointId?'selected':''}" style="left:${Number(n.x)*100}%;top:${Number(n.y)*100}%" data-node="${esc(n.id)}" aria-label="查看 ${esc(n.title||n.id)}"></button>`).join('');
  document.querySelectorAll('.node-hit').forEach(el=>el.onclick=()=>{state.selectedPointId=el.dataset.node;renderFrame();});
  const node = frame.nodes.find(n=>n.id===state.selectedPointId);
  $('pointDetail').classList.toggle('empty', !node);
  $('pointState').textContent = node ? node.status : '点击节点';
  $('pointDetail').innerHTML = node ? `<div class="point-title"><strong>${esc(node.title)}</strong></div><p class="point-content">${esc(node.content)}</p><div class="point-facts"><span><small>账本状态</small><b>${esc(node.status)}</b></span><span><small>访问状态</small><b>${esc(node.access_state ?? node.evidence_level)}</b></span><span><small>信息素</small><b>${Number(frame.pheromone[node.id]||0).toFixed(2)}</b></span></div>${frame.traversal?`<p>距原点 D${Number(node.depth)} · 访问 ${Number(node.visits)} 次 · 展开 ${Number(node.expansions)} 次 · 抑制强度 ${Number(node.pheromone||0).toFixed(3)}</p><p>评分贡献 ${(-Number(frame.traversal.parameters.pheromone_strength) * Number(node.pheromone || 0)).toFixed(3)} · 最近沉积动作 #${Number(node.marked_at)} · 每完成动作蒸发 ${Number(frame.traversal.parameters.evaporation) * 100}%</p>`:''}<p>${esc(node.executed_query || node.query)}</p>${node.work_id ? `<p>论文组访问 ${Number(node.group_visits || 0)} 次 · ${(node.source_aliases || []).length} 个入口${node.alias_of ? ` · 共用节点 ${esc(node.alias_of)}` : ""}</p>` : ""}<a href="${esc(safeUrl(node.source))}" target="_blank" rel="noopener noreferrer">${esc(node.source)}</a><p>${esc((node.claims||[]).join('；'))}</p><small>${esc(node.work_id||'研究实体未识别')}</small>` : '<p>点击节点，检查当时的来源、主题复核与共享记忆。</p>';
  $('traceSummary').textContent = `${frame.kind} · ${frame.reason||frame.stop_reason||frame.provider_id||'kernel'}`;
  if (traceFrames !== state.frames || traceLength !== state.frames.length) {
    $('traceTicks').innerHTML = state.frames.map((event, index) => `<span class="trace-tick ${event.status === 'verified' ? 'verified' : event.status === 'blocked' ? 'rejected' : ''}" data-frame="${index}" title="${esc(event.kind)} #${esc(event.seq)}"></span>`).join('');
    traceFrames = state.frames;
    traceLength = state.frames.length;
  }
  activeTraceTick?.classList.remove('active');
  activeTraceTick = $('traceTicks').children[state.cursor];
  activeTraceTick?.classList.add('active');
  $('routeDetail').textContent = JSON.stringify({provider:frame.provider_id,query:frame.query,weights:frame.allocation_weights,budget:frame.budget,providers:frame.providers,evidence:frame.evidence_stats},null,2);
  $('workflowPanel').hidden=!frame.workflow;
  if(frame.workflow) renderWorkflow(frame.workflow);
  renderTraversal(frame.traversal, frame);
  renderDecision(frame);
  renderRelations(frame);
  // Exclude full snapshots here; they remain available in the exported JSON.
  const omit = new Set(['nodes','agents','regions','edges','pheromone','providers','bridge_links','pheromone_routes','adjacent']);
  $('eventDetail').textContent = JSON.stringify(Object.fromEntries(Object.entries(frame).filter(([k])=>!omit.has(k))),null,2);
}
function renderSources() {
  const term = $('sourceSearch').value.toLowerCase(), filter = $('sourceFilter').value;
  const rows = sourceRows.filter(s=>(filter==='all'||(s.review?.decision||'pending')===filter) && JSON.stringify(s).toLowerCase().includes(term));
  $('sourceCount').textContent = `${rows.length} / ${sourceRows.length} URL`;
  $('sourceRows').innerHTML = rows.map(s=>`<tr><td><a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a><small>${esc(s.url)}</small><details><summary>${(s.queries||[]).length} 条入账查询</summary>${(s.queries||[]).map(q=>`<p>${esc(q)}</p>`).join('')}<small>${esc((s.providers||[]).join(' / '))}</small></details></td><td>${esc(decisionLabel[s.review?.decision||'pending'])}<small>${esc(s.review?.access_state ?? s.review?.evidence_level ?? 'pending')}</small><small>当前评估 ${esc(s.review?.evaluation_status||'未执行动态评估')}</small><small>${esc(s.review?.work_id||'未归并研究实体')}</small></td><td><p>${esc(s.review?.rationale||'仅有检索摘要，尚未内容复核。')}</p>${(s.review?.claims||[]).map(c=>`<p>${esc(c)}</p>`).join('')}${s.review?`<details><summary>证据摘录与记录</summary><p>${esc(s.review.source_excerpt)}</p><small>${esc(s.review.read_ref)}</small></details>`:''}</td></tr>`).join('') || '<tr><td colspan="3">没有符合筛选条件的来源</td></tr>';
}
function renderSummary(summary) {
  if (summary) {
    const execution = summary.workflow?.host_execution;
    const status = execution?.status || summary.stop_reason;
    const quota = Number.isInteger(execution?.weekly_observed) && Number.isInteger(execution?.weekly_baseline)
      ? ` · 周额度读数 ${execution.weekly_baseline}% → ${execution.weekly_observed}% · 本窗上限 ${execution.weekly_ceiling}%` : '';
    const allowance = summary.workflow?.boundary ? '' : ` / ${summary.budget?.policy?.request_budget ?? '?'}`;
    $('campaignSummary').textContent = `查询 ${summary.requests_used}${allowance} · 来源 ${summary.source_urls} URL · 内容复核 ${summary.content_reviews}（相关 ${summary.relevant_reviews}）\n${hostStageLabel[status] || status}${quota}`;
  } else {
    $('campaignSummary').textContent = '没有真实运行摘要。';
  }
  $('pendingList').textContent = summary?.pending_requests?.length ? summary.pending_requests.map(r=>`${r.action_type||r.provider_id}\n${r.query||r.url||r.proposal_id||r.reason||''}\n${r.request_file}`).join('\n\n') : '无待处理请求';
  $('pendingList').style.whiteSpace = 'pre-wrap';
  $('queryHistory').innerHTML = (summary?.query_history||[]).map(q=>`<p><b>${esc(q.provider_id)}</b> · ${esc(q.query)}<br>${q.status?`状态 ${esc(q.status)}`:`返回 ${q.result_count} 条；入账入口 ${q.ingested_records} 条`}${q.additional_queries?.length?`<br>宿主规划后续 ${esc(q.additional_queries.join(' / '))}`:''}<br><small>${esc(q.raw_ref||q.action_id)}</small></p>`).join('') || '此事件包没有查询记录。';
}
function renderQueryFeedback(feedback) {
  if (queryReplayFrames !== state.frames || queryReplayLength !== state.frames.length) {
    queryReplayFrames = state.frames;
    queryReplayLength = state.frames.length;
    queryReplayIndex = new Map();
    state.frames.forEach((frame, index) => {
      if (frame.kind === 'ai_search_decided') {
        queryReplayIndex.set(frame.search_assessment?.action_id ?? frame.action_id, index);
      }
    });
    renderedQueryFeedback = null;
  }
  if (renderedQueryFeedback === feedback) return;
  renderedQueryFeedback = feedback;
  const panel = $('queryFeedbackList');
  if (!feedback.length) {
    panel.innerHTML = '<p>当前事件尚无查询记录。</p>';
    return;
  }
  const depths = new Map();
  for (const query of feedback) {
    if (Number.isInteger(query.traversal_depth)) {
      const depth = query.traversal_depth;
      depths.set(depth, (depths.get(depth) || 0) + 1);
    }
  }
  const layers = [...depths].sort(([left], [right]) => left - right).map(([depth, count]) => `D${depth} × ${count}`);
  const count = value => Number.isInteger(value) ? String(value) : '—';
  const latest = [...feedback].reverse();
  panel.innerHTML = `<p class="help-text">最近 ${latest.length} 条。${layers.length ? esc(layers.join(' · ')) + '。' : ''}论文新增为暂定身份，实际阅读和证据在来源表记录。</p>
    <div class="table-scroll"><table class="query-feedback-table"><thead><tr><th scope="col">查询</th><th scope="col">实际层级</th><th scope="col">检查</th><th scope="col">范围内</th><th scope="col">选读</th><th scope="col">新增论文</th></tr></thead><tbody>
    ${latest.map(query => {
      const depth = Number.isInteger(query.traversal_depth) ? `D${query.traversal_depth}` : '—';
      const replay = queryReplayIndex.get(query.action_id);
      const source = [query.provider_id, laneLabel[query.coverage_lane], query.cache_reuse ? '复用真实返回' : ''].filter(Boolean).join(' · ');
      return `<tr><th scope="row" class="query-feedback-query"><span>${esc(query.query)}</span><small>${esc(source)}</small>
        ${query.query_reason || query.shortfall_reason ? `<details><summary>查询与候选判定</summary><p>${esc(query.query_reason)}</p><p>${esc(query.shortfall_reason)}</p></details>` : ''}
        ${replay === undefined ? '' : `<button type="button" class="text-button query-replay" data-frame="${replay}">查看回放帧</button>`}
        </th><td data-label="实际层级">${depth}</td><td data-label="检查">${count(query.considered_rows ?? query.returned_rows)}</td>
        <td data-label="范围内">${count(query.scope_allowed_rows)}</td><td data-label="选读">${count(query.selected_papers)}</td>
        <td data-label="新增论文">${count(query.new_papers)}</td></tr>`;
    }).join('')}</tbody></table></div>`;
}
$('queryFeedbackList').onclick = event => {
  const button = event.target.closest('.query-replay');
  if (!button) return;
  state.playing = false;
  state.cursor = Number(button.dataset.frame);
  renderFrame();
  $('aiSearchPanel').scrollIntoView({block: 'nearest'});
  $('aiSearchPanel').focus({preventScroll: true});
};
function renderWorkflow(workflow) {
  const boundary = workflow.boundary;
  const finalizedText = workflow.finalized ? ` · 已封存锁定（${workflow.finalized.stop_reason}）` : '';
  const boundaryText = boundary ? ` · 外层观测 ${boundary.current_searches}/${boundary.required_searches} · 连续低收益窗口 ${boundary.low_streak}/${boundary.required_low_windows}` : '';
  $('workflowSummary').textContent = workflow.traversal
    ? `搜索 ${workflow.usage.search || 0} · 阅读 ${workflow.usage.read || 0} · 邻域展开 ${workflow.usage.expand || 0} · 工具调用 ${workflow.tool_calls_used}${boundary ? '' : ' / ' + workflow.tool_budget} · ${hostStageLabel[workflow.stop_reason] || workflow.stop_reason}${finalizedText}${boundaryText}`
    : `Epoch ${workflow.epoch} · 已执行动作 ${workflow.actions_used} · 工具计量 ${workflow.tool_calls_used} / ${workflow.tool_budget} · ${workflow.stop_reason}${finalizedText}。各类累计用量 ${JSON.stringify(workflow.usage)}。额度 ${JSON.stringify(workflow.limits)}。`;
  for (const option of $('budgetKind').options) {
    option.hidden = Boolean(workflow.traversal) && ['plan_budget','review_budget','challenge_budget'].includes(option.value);
  }
  $('effectList').innerHTML = Object.entries(workflow.effects || {}).map(([id, effect]) => `<p>
    <b>${esc(id)}</b> · ${esc(effect.status)}<br>
    新候选 ${(effect.new_candidates || []).length} · 重新评估 ${effect.evaluations || 0}
  </p>`).join('') || '<p>尚无能力激活记录</p>';
  $('claimList').innerHTML = (workflow.claims || []).map(claim => `<p>
    ${esc(claim.statement)}<br>${esc(claim.status)} · 独立支持组 ${Number(claim.independent_support || 0)}
    · 反证 ${(claim.opposes || []).length}
    ${claim.id === workflow.incumbent ? ' · 当前主结论' : ''}
    ${claim.id === workflow.challenger ? ' · 当前挑战结论' : ''}
  </p>`).join('') || '<p>等待内容提取与结论登记</p>';
  const writable = Boolean(campaign?.summary?.workflow && !workflow.finalized);
  renderQueryFeedback(workflow.query_feedback || []);
  for (const id of ['pauseWorkflow', 'resumeWorkflow', 'updateBudget']) {
    $(id).disabled = !writable || controlBusy;
  }
}
function renderTraversal(traversal, frame) {
  $('traversalPanel').hidden = !traversal;
  $('pheromoneLegend').hidden = !traversal;
  for (const id of ['effectList', 'proposalList']) $(id).closest('details').hidden = Boolean(traversal);
  if (!traversal) return;
  $('researchScope').textContent = traversal.scope ? `${traversal.scope} 范围判定排除 ${traversal.scope_excluded || 0} 项。` : '';
  const assessment = traversal.last_search_assessment;
  $('aiSearchPanel').hidden = !assessment;
  if (assessment) {
    $('aiQueryDecision').textContent = `提议查询 ${assessment.proposed_query}。实际执行 ${assessment.executed_query}。${assessment.query_reason} ${assessment.goal_link}`;
    $('aiSelectionReason').textContent = `${assessment.selection_reason} 已检查 ${assessment.reviewed_count} 项。${assessment.shortfall_reason || ''} 已识别论文 ${traversal.identified_papers} 篇，历史别名节点 ${traversal.paper_alias_nodes} 个，待识别来源 ${traversal.unidentified_sources} 个。`;
    $('aiWorkGroups').innerHTML = (assessment.work_groups || []).map(group => `<p><b>${esc(group.work_id)}</b> · ${group.urls.length} 个入口<br>${esc(group.reason)}<br><a href="${esc(safeUrl(group.preferred_url))}" target="_blank" rel="noopener noreferrer">${esc(group.preferred_url)}</a></p>`).join('');
    const labels = {read:'阅读入口',alias:'论文别名',defer:'保留待选',exclude:'排除'};
    $('aiSearchRows').innerHTML = assessment.results.map(row => `<tr><td><a href="${esc(safeUrl(row.url))}" target="_blank" rel="noopener noreferrer">${esc(row.title)}</a></td><td>${esc(row.work_id || '未归组')}</td><td>${labels[row.selection] || esc(row.selection)}</td><td>${Number(row.relevance).toFixed(2)}</td><td>${esc(row.selection_reason)}<small>${esc(row.scope_reason)}</small></td></tr>`).join('');
  }
  const counts = traversal.coverage_counts;
  const relevant = counts.relevant ?? frame.evidence_stats?.verified_observations;
  $('coverageBreakdown').innerHTML = [
    ['主题已搜索', counts.searched, counts.topics],
    [traversal.identified_papers ? '论文组与待识别来源读取' : '来源读取尝试', counts.attempted, counts.sources],
    ['相关内容', relevant, counts.sources],
    ['来源待读', counts.sources - counts.attempted, counts.sources]
  ].map(([label, value, total]) => `<div><small>${label}</small><strong>${value ?? '未知'} / ${total}</strong></div>`).join('');
  $('branchRows').innerHTML = traversal.branches.map(branch => `<tr><td>${esc(branch.id === 'origin' ? '原点与初始来源' : branch.title)}</td><td>${branch.searched} / ${branch.topics}</td><td>${branch.attempted} / ${branch.sources}</td><td>${branch.blocked}</td></tr>`).join('');
  const depths = new Map(frame.nodes.map(node => [node.id, node.depth]));
  const moves = [...(traversal.outward_moves || [])].sort((left, right) => depths.get(left.node_id) - depths.get(right.node_id));
  $('outwardMoves').innerHTML = moves.map(move => `<p><b>${esc(move.axis)}</b> · ${esc(move.from)} → ${esc(move.to)}<br>${move.searched ? '已执行搜索' : '待执行搜索'} · ${esc(move.query)}</p>`).join('') || '<p>当前帧尚无带方向记录的外扩转移。</p>';
  const nodeNames = new Map(frame.nodes.map(node => [node.id, `D${node.depth} ${node.title}`]));
  $('walkerPaths').innerHTML = frame.pheromone_routes.map(route => `<p style="border-color:${colorFor({role:'walker',agent_id:route.agent_id})}"><b>${esc(route.agent_id)}</b> · 访问顺序<br>${route.nodes.map(id => esc(nodeNames.get(id))).join(' → ')}</p>`).join('');
  const searchDepth = Number.isInteger(traversal.max_executed_search_depth)
    ? ` · 最深实际检索 D${traversal.max_executed_search_depth}` : '';
  $('traversalSummary').textContent = `外扩边界 D${traversal.wave}${searchDepth} · 最深访问 D${traversal.max_visited_depth} · 已访问 ${traversal.visited} / 已发现 ${traversal.discovered} 点 · 内层待访 ${traversal.inner_gaps} · 外侧待访 ${traversal.outside_wave} · 阈值外 ${traversal.below_precision} · 待展开主题 ${traversal.unexpanded_topics} · 抑制重复发现 ${traversal.duplicates_suppressed} 次。`;
  $('shellRows').innerHTML = traversal.shells.map(shell => `<tr><td>D${Number(shell.depth)}</td><td>${Number(shell.discovered)}</td><td>${Number(shell.visited)}</td><td>${Number(shell.discovered - shell.visited)}</td></tr>`).join('');
  $('applyTraversal').disabled = !campaign?.summary?.workflow || Boolean(campaign?.summary?.workflow?.finalized) || controlBusy;
}

const decisionComponents = [
  ['relevance', '相关性'], ['attraction', '正向招募'],
  ['pheromone', '信息素'], ['distance', '距离'], ['occupancy', '方向占用'], ['depth', '目标层'],
  ['blocked_host', '访问受阻'], ['memory', '记忆'], ['workload', '工作量'],
];
function renderDecisionContributions(chosen) {
  const panel = $('decisionContributions');
  panel.hidden = !chosen;
  if (!chosen) return;
  const scores = decisionComponents
    .filter(([key]) => Number.isFinite(chosen.components[key]))
    .map(([key, label]) => [label, chosen.components[key]]);
  const scale = Math.max(0.001, ...scores.map(([, score]) => Math.abs(score)));
  panel.innerHTML = `<p class="help-text">选中项各分量 · 左侧扣分，右侧加分。同一次选择按最大绝对值缩放。</p>
    <ul>${scores.map(([label, value]) => {
      const width = 50 * Math.abs(value) / scale;
      const displayed = value > 0 ? `+${value.toFixed(3)}` : value.toFixed(3);
      return `<li><span>${label}</span><span class="decision-bar-track" aria-hidden="true"><i class="${value < 0 ? 'deduction' : 'addition'}" style="left:${value < 0 ? 50 - width : 50}%;width:${width}%"></i></span><b>${displayed}</b></li>`;
    }).join('')}</ul>`;
}
function renderDecision(frame) {
  if (!frame.traversal) return;
  const agent = frame.agents.find(item => item.agent_id === state.selectedAgent) || frame.agents[0];
  const decision = agent?.routing_decision;
  if (!decision) {
    const prior = state.frames.slice(0, state.cursor + 1).reverse().find(item => item.kind === 'action_selected' && item.agent_id === agent?.agent_id);
    $('decisionSummary').textContent = `${agent?.agent_id || ''} · 历史步骤未保存候选评分。${prior?.reason ? '原始选择原因 ' + prior.reason : ''}`;
    $('decisionGates').textContent = '下次新选点将保存当前位置、候选评分和补漏原因。历史图中展示的关联路径按该帧已知关系计算。';
    $('decisionRows').innerHTML = '';
    renderDecisionContributions(null);
    return;
  }
  const chosen = decision.selected, gates = decision.gates;
  const names = new Map(frame.nodes.map(node => [node.id, node.title]));
  $('decisionSummary').textContent = `${agent.agent_id} · ${laneLabel[decision.coverage_lane] ? laneLabel[decision.coverage_lane] + ' · ' : ''}第 ${decision.tick} 个已完成动作后选点 · ${chosen.title} · 距上个完成位置 ${chosen.hops} 条关系边 · ${decision.coverage_guard ? '本次优先补最早任务，由最近空闲个体接手' : '本次选择总分最高的个体与任务组合'}。${chosen.path.map(id => names.get(id) || id).join(' → ')}`;
  $('decisionGates').textContent = `可执行任务 ${gates.eligible_actions} · 通过范围及占用检查 ${gates.scope_and_lease_allowed} · D${gates.wave} 内候选 ${gates.inside_wave} · 空闲个体 ${gates.free_workers} · 已占用节点 ${gates.busy_nodes}。显示选中项及最多五项备选，每项备选列出其得分最高的个体。`;
  renderDecisionContributions(chosen);
  $('decisionRows').innerHTML = [chosen, ...decision.alternatives].map((row, index) => `<tr class="${index === 0 ? 'chosen-candidate' : ''}" data-node="${esc(row.node_id)}"><td><button class="text-button candidate-node" data-node="${esc(row.node_id)}">${index === 0 ? '✓ ' : ''}${esc(row.title)}</button><small>${esc(row.agent_id)} · ${esc(row.kind)} · #${row.seq} · τ ${Number(row.trail).toFixed(3)} · ${row.hops} 边</small></td>${['relevance','attraction','pheromone','distance','occupancy','depth','blocked_host','memory','workload'].map(key => `<td>${Number.isFinite(row.components[key]) ? Number(row.components[key]).toFixed(3) : '—'}</td>`).join('')}<td><b>${Number(row.score).toFixed(3)}</b></td></tr>`).join('');
  $('decisionRows').querySelectorAll('.candidate-node').forEach(button => button.onclick = () => { state.selectedPointId = button.dataset.node; renderFrame(); });
}
function renderRelations(frame) {
  const relations = frame.source_relations || frame.workflow?.relations || [];
  $('relationList').innerHTML = relations.map(relation => `<p>
    <a href="${esc(safeUrl(relation.from))}" target="_blank" rel="noopener">${esc(relation.from)}</a>
    → ${esc(relation.kind)} →
    <a href="${esc(safeUrl(relation.to))}" target="_blank" rel="noopener">${esc(relation.to)}</a>
  </p>`).join('') || '<p>当前事件尚无来源关系</p>';
  $('proposalList').innerHTML = (frame.proposals || []).map(proposal => `<p>
    <b>${esc(proposal.title)}</b> · ${esc(proposal.kind)} · ${esc(proposal.status)} ${proposal.challenging_agents?.length ? ' · 复核受挑战' : ''}
    <small>${esc(proposal.proposal_id)}</small>
  </p>`).join('') || '<p>当前事件尚无提案</p>';
}
function renderActions() {
  const filter = $('actionFilter').value;
  const rows = actionRows.filter(action => filter === 'all' || action.status === filter);
  $('actionCount').textContent = `${rows.length} / ${actionRows.length}`;
  $('actionRows').innerHTML = rows.map(action => `<tr>
    <td><b>${esc(action.kind)}</b><small>${esc(action.action_id)}</small>
      <small>前序 ${esc(action.payload.parent || action.payload.retry_of || '起点')}</small></td>
    <td>${esc(action.status)}
      ${action.status === 'failed' && campaign?.summary.workflow ? `<br><button class="ghost-button retry-action" data-action="${esc(action.action_id)}">创建重试</button>` : ''}</td>
    <td>${esc(action.payload.query || action.payload.url || action.payload.proposal_id || action.payload.reason || '')}
      <small>${esc(action.error || '')}</small></td>
  </tr>`).join('') || '<tr><td colspan="3">没有符合条件的动作</td></tr>';
  document.querySelectorAll('.retry-action').forEach(button => {
    button.onclick = guard(() => controlWorkflow({retry_action_id:button.dataset.action}));
  });
}
async function controlWorkflow(change) {
  if(!campaign?.summary.workflow)throw new Error('先加载主动工作流');
  const id=campaign.summary.run_id;
  controlBusy=true;
  for(const button of ['pauseWorkflow','resumeWorkflow','updateBudget','applyTraversal'])$(button).disabled=true;
  try {
    await api('/api/control',{run_id:id,...change});
    if(change.paused===false)await api('/api/advance',{run_id:id});
    if(campaign?.summary.run_id===id)await loadCampaign(id);
  } finally {
    controlBusy=false;
    for(const button of ['pauseWorkflow','resumeWorkflow','updateBudget','applyTraversal'])$(button).disabled=!campaign?.summary.workflow;
  }
}
function stopLive() { liveEvents?.close(); liveEvents=null; }
async function listRuns(selectId) {
  const data = await api('/api/campaigns');
  $('runSelect').innerHTML = data.campaigns.map(r=>`<option value="${esc(r.run_id)}">${esc(r.run_id)} · ${r.source_urls} URL</option>`).join('');
  if(selectId) $('runSelect').value=selectId;
  return data.campaigns;
}
async function loadCampaign(id) {
  const seq = ++loadSeq;
  activeLoadAbort?.abort();
  const controller = new AbortController();
  activeLoadAbort = controller;
  stopLive(); showError(null);
  let data;
  try {
    data = await api(`/api/campaign?id=${encodeURIComponent(id)}&view=replay`, undefined, controller.signal);
  } catch (err) {
    if (err?.name === 'AbortError' || seq !== loadSeq) return;
    throw err;
  }
  if (seq !== loadSeq) return;
  campaign=data; sourceRows=data.sources||[]; actionRows=data.actions||[];
  $('workflowPanel').hidden=!data.summary.workflow;
  $('runId').textContent=id; setMode(data.summary.source_mode==='real'?'real':data.summary.source_mode==='fixture'?'fixture':'external');
  loadFrames(decodeReplay(data.trace)); state.cursor=Math.max(0,state.frames.length-1); state.playing=false; $('playToggle').textContent='▶'; renderFrame();
  renderSources(); renderSummary(data.summary);
  renderActions();
  const parameters = data.summary.workflow?.traversal?.parameters;
  if (parameters) {
    for (const [id, key] of [['traversalStep','step_size'], ['traversalDensity','density'], ['traversalPrecision','precision'], ['traversalStrength','pheromone_strength'], ['traversalEvaporation','evaporation']]) $(id).value = parameters[key];
  }
  $('reportLink').href=`/api/report?id=${encodeURIComponent(id)}`; $('reportLink').hidden=false;
  $('advanceRun').disabled=false;
  let text;
  try {
    const response=await fetch($('reportLink').href, {signal: controller.signal});
    if(!response.ok)throw new Error('文字报告读取失败');
    text=await response.text();
  } catch (err) {
    if (err?.name === 'AbortError' || seq !== loadSeq) return;
    throw err;
  }
  if (seq !== loadSeq) return;
  $('reportText').textContent=text;
}
async function runCodex() {
  showError(null);
  const result=await api('/api/run',{goal:$('goalInput').value,search_context:$('scopeInput').value.trim()?{scope:$('scopeInput').value.trim()}:{},agents:Number($('agentsInput').value),epoch_actions:Number($('roundsInput').value),request_budget:Number($('budgetInput').value),read_budget:Number($('readBudgetInput').value),tool_budget:Number($('toolBudgetInput').value),step_size:Number($('createStep').value),density:Number($('createDensity').value),precision:Number($('createPrecision').value),pheromone_strength:Number($('createPheromone').value)});
  await listRuns(result.summary.run_id); await loadCampaign(result.summary.run_id);
}
async function runDemo() {
  ++loadSeq; activeLoadAbort?.abort(); activeLoadAbort=null;
  stopLive(); campaign=null; sourceRows=[]; actionRows=[];renderActions(); renderSources();renderSummary(null); $('reportText').textContent='合成演示不生成研究报告。';$('reportLink').hidden=true;$('advanceRun').disabled=true;
  await api('/api/demo',{agents:6,rounds:12});loadFrames([]);setMode('demo');
  liveEvents=new EventSource('/api/events');
  liveEvents.addEventListener('frame',e=>{const raw=JSON.parse(e.data);if(raw.source_mode!=='demo')return;if(state.frames.some(f=>f.seq===raw.seq&&f.run_id===raw.run_id))return;state.frames.push(normalizedFrame(raw,state.frames.length));state.cursor=state.frames.length-1;$('runId').textContent=raw.run_id;renderFrame();});
}
async function connectBridge() {
  ++loadSeq; activeLoadAbort?.abort(); activeLoadAbort=null;
  stopLive();campaign=null;sourceRows=[];actionRows=[];renderActions();renderSources();renderSummary(null);setMode('external');
  $('reportText').textContent='实时事件桥不提供持久 campaign 来源表和文字报告。';$('reportLink').hidden=true;$('advanceRun').disabled=true;
  const accept=raw=>{
    if(raw.run_id && $('runId').textContent!==raw.run_id){loadFrames([]);$('runId').textContent=raw.run_id;}
    if(state.frames.some(f=>f.seq===raw.seq&&f.run_id===raw.run_id))return;
    setMode(raw.source_mode==='demo'?'demo':'external');
    state.frames.push(normalizedFrame(raw,state.frames.length));state.cursor=state.frames.length-1;renderFrame();
  };
  const data=await api('/api/session');loadFrames([]);$('runId').textContent=data.run_id;
  (data.frames||[]).forEach(accept);
  liveEvents=new EventSource('/api/events');liveEvents.addEventListener('frame',e=>accept(JSON.parse(e.data)));
  liveEvents.onerror=()=>showError('实时事件桥断开，浏览器将尝试重连；已收事件保留。');
}
async function exportJson() {
  if (campaign) {
    const response = await fetch(`/api/export?id=${encodeURIComponent(campaign.summary.run_id)}`);
    if (!response.ok) throw new Error('事件导出失败');
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = `${campaign.summary.run_id}-trace.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return;
  }
  const data={schema_version:'3',run_id:$('runId').textContent,source_mode:state.mode||'external',frames:state.frames,summary:campaign?.summary,sources:sourceRows,actions:actionRows,report:$('reportText').textContent};
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
  const a=document.createElement('a');a.href=url;a.download=`${$('runId').textContent}-trace.json`;a.click();URL.revokeObjectURL(url);
}
function guard(fn) {return async()=>{try{await fn();}catch(error){showError(error);}};}
function decodeReplay(trace) {
  if (!trace.encoding) return trace.frames;
  if (trace.encoding !== 'shared-sections-v1') throw new Error('回放编码不受支持');
  return trace.frames.map(frame => {
    const {_refs, ...value} = frame;
    for (const [field, index] of Object.entries(_refs)) {
      if (!Number.isInteger(index) || !trace.sections[field] || index < 0 || index >= trace.sections[field].length) throw new Error('回放引用无效');
      value[field] = trace.sections[field][index];
    }
    return value;
  });
}
$('loadRun').onclick=guard(()=>loadCampaign($('runSelect').value));
$('advanceRun').onclick=guard(async()=>{if(!campaign)throw new Error('先加载真实运行');await api('/api/advance',{run_id:campaign.summary.run_id});await loadCampaign(campaign.summary.run_id);});
$('runCodex').onclick=guard(runCodex);$('demoRun').onclick=guard(runDemo);$('exportJson').onclick=exportJson;
$('liveBridge').onclick=guard(connectBridge);
$('pauseWorkflow').onclick=guard(()=>controlWorkflow({paused:true}));
$('resumeWorkflow').onclick=guard(()=>controlWorkflow({paused:false}));
$('updateBudget').onclick=guard(()=>controlWorkflow({budgets:{[$('budgetKind').value]:Number($('budgetLimit').value)}}));
$('applyTraversal').onclick=guard(()=>controlWorkflow({parameters:{step_size:Number($('traversalStep').value),density:Number($('traversalDensity').value),precision:Number($('traversalPrecision').value),pheromone_strength:Number($('traversalStrength').value),evaporation:Number($('traversalEvaporation').value)}}));
$('actionFilter').onchange=renderActions;
$('sourceSearch').oninput=renderSources;$('sourceFilter').onchange=renderSources;
$('importTrace').onchange=guard(async()=>{
  const file=$('importTrace').files[0];if(!file)return;if(file.size>100*1024*1024)throw new Error('事件包超过 100 MB');
  const data=JSON.parse(await file.text());if(!Array.isArray(data.frames)||data.frames.some(f=>!Array.isArray(f.nodes)||!Array.isArray(f.agents)))throw new Error('事件包缺少 frames/nodes/agents');
  ++loadSeq;activeLoadAbort?.abort();activeLoadAbort=null;
  stopLive();campaign=null;actionRows=data.actions||[];renderActions();state.playing=false;loadFrames(data.frames);sourceRows=data.sources||[];renderSources();renderSummary(data.summary);setMode('external');$('runId').textContent=data.run_id||file.name;$('reportLink').hidden=true;$('reportText').textContent=data.report||'导入包不包含服务器文字报告。';$('advanceRun').disabled=true;
});
$('playToggle').onclick=()=>{state.playing=!state.playing;state.lastTick=0;$('playToggle').textContent=state.playing?'Ⅱ':'▶';renderFrame();};
for(const [id,delta] of [['stepBack',-1],['stepForward',1]])$(id).onclick=()=>{state.playing=false;state.cursor=Math.max(0,Math.min(state.frames.length-1,state.cursor+delta));$('playToggle').textContent='▶';renderFrame();};
$('timeline').oninput=e=>{state.playing=false;state.cursor=Number(e.target.value);$('playToggle').textContent='▶';renderFrame();};
$('speedInput').onchange=e=>{state.speed=Number(e.target.value);renderFrame();};
$('showPheromone').onchange=e=>{state.showPheromone=e.target.checked;renderFrame();};
$('showRoutes').onchange=e=>{state.showRoutes=e.target.checked;renderFrame();};
$('showOutward').onchange=e=>{state.showOutward=e.target.checked;renderFrame();};
$('fitView').onclick=()=>{resizeCanvas();renderFrame();};$('clearTrace').onclick=()=>{stopLive();state.playing=false;loadFrames([]);};
window.addEventListener('resize',()=>{resizeCanvas();renderFrame();});
let renderRequest = null;
let renderTimer = null;
let lastRenderTime = 0;
let playbackTimer = null;
function renderFrame() {
  clearTimeout(playbackTimer);
  if (document.hidden || renderRequest !== null || renderTimer !== null) return;
  renderTimer = setTimeout(() => {
    renderTimer = null;
    renderRequest = requestAnimationFrame(() => {
      renderRequest = null;
      lastRenderTime = performance.now();
      const frame = traversalView(state.frames[state.cursor] || fallbackFrame());
      updateUI(frame);
      drawField(frame, performance.now());
      $('timeline').max = Math.max(0, state.frames.length - 1);
      $('timeline').value = state.cursor;
      if (state.playing && state.cursor < state.frames.length - 1) {
        playbackTimer = setTimeout(() => { state.cursor++; renderFrame(); }, 650 / state.speed);
      } else if (state.playing) {
        state.playing = false;
        $('playToggle').textContent = '▶';
      }
    });
  }, Math.max(0, 80 - (performance.now() - lastRenderTime)));
}
document.addEventListener('visibilitychange', () => {
  clearTimeout(playbackTimer);
  if (document.hidden) {
    clearTimeout(renderTimer);
    renderTimer = null;
    cancelAnimationFrame(renderRequest);
    renderRequest = null;
  } else {
    renderFrame();
  }
});
function loadFrames(frames){
  state.frames=(frames||[]).map(normalizedFrame);state.cursor=0;state.selectedPointId=null;
  const agents = state.frames.at(-1)?.agents || [];
  state.selectedAgent = [...agents].filter(agent => agent.routing_decision).sort((left, right) => right.routing_decision.tick - left.routing_decision.tick)[0]?.agent_id || agents[0]?.agent_id || null;
  const moments=[['起点',0],['首次外扩',state.frames.findIndex(f=>f.kind==='traversal_wave_advanced')],['共享防重',state.frames.findIndex(f=>f.traversal?.duplicates_suppressed>0)],['宿主等待',state.frames.findIndex(f=>['host_search_requested','host_action_requested'].includes(f.kind))],['首次入账',state.frames.findIndex(f=>f.kind==='candidates_ingested')],['内容复核',state.frames.findIndex(f=>f.kind==='content_reviewed')],['扩域生效',state.frames.findIndex(f=>f.kind==='capability_effect_checked')],['评估生效',state.frames.findIndex(f=>f.kind==='evaluator_effect_checked')],['最终',state.frames.length-1]].filter(([,i])=>i>=0&&i<state.frames.length);
  const outwardMoments = [['方向提议', state.frames.findIndex(frame => frame.kind === 'traversal_outward_discovered')], ['方向搜索', state.frames.findIndex(frame => frame.traversal?.outward_moves?.some(move => move.searched))]].filter(([, index]) => index >= 0);
  moments.splice(1, 0, ...outwardMoments);
  const firstAssessment = state.frames.findIndex(frame => frame.kind === 'ai_search_decided');
  const lastAssessment = state.frames.findLastIndex(frame => frame.kind === 'ai_search_decided');
  if (firstAssessment >= 0) moments.push(['AI 首次判断', firstAssessment]);
  if (lastAssessment > firstAssessment) moments.push(['AI 最近判断', lastAssessment]);
  const explained = state.frames.findLastIndex(frame => frame.kind === 'action_selected' && frame.routing_decision);
  if (explained >= 0) moments.push(['最近选点依据', explained]);
  const compared = state.frames.findLastIndex(frame => frame.kind === 'action_selected' && frame.routing_decision?.alternatives.length);
  if (compared >= 0 && compared !== explained) moments.push(['候选比较', compared]);
  $('keyframes').innerHTML=moments.map(([name,i])=>`<button class="text-button" data-frame="${i}">${name} · #${state.frames[i].seq}</button>`).join('');
  $('keyframes').querySelectorAll('button').forEach(button=>button.onclick=()=>{state.playing=false;state.cursor=Number(button.dataset.frame);if(state.frames[state.cursor].routing_decision)state.selectedAgent=state.frames[state.cursor].agent_id;$('playToggle').textContent='▶';renderFrame();});
  renderFrame();
}
resizeCanvas();loadFrames([]);
guard(async()=>{const runs=await listRuns();const requested=new URLSearchParams(location.search).get('run');if(runs.length)await loadCampaign(runs.find(run=>run.run_id===requested)?.run_id||runs[0].run_id);else{$('connectionLabel').textContent='没有保存的真实运行';}})();
