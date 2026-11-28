const $ = (id) => document.getElementById(id);
const canvas = $('swarmCanvas'); const ctx = canvas.getContext('2d');
const ROLE_COLORS = { scout:'#71e4dc', bridge:'#a68aff', auditor:'#f08cb8', forager:'#f1d38a' };
const state = { frames:[], cursor:0, playing:false, speed:1, selectedAgent:'scout-01', selectedPointId:null, connected:false, session:null, lastTick:0 };
state.showPheromone = true;
state.showRoutes = true;
state.showOutward = false;

// Project only the visible frame. Shared replay objects and original exports stay intact.
function traversalView(raw) {
  if (!raw.traversal) return raw;
  const nodes = raw.nodes.map(node => ({...node}));
  const byId = new Map(nodes.map(node => [node.id, node]));
  const children = new Map();
  const adjacent = new Map(nodes.map(node => [node.id, []]));
  for (const edge of raw.edges) {
    if (!byId.has(edge.from) || !byId.has(edge.to)) continue;
    if (!children.has(edge.from)) children.set(edge.from, []);
    children.get(edge.from).push(edge.to);
    adjacent.get(edge.from).push(edge.to);
    adjacent.get(edge.to).push(edge.from);
  }
  const branches = [...new Set((children.get('origin') || []).filter(id => byId.get(id).node_type === 'topic'))];
  const seen = new Set(['origin']), queue = ['origin'];
  byId.get('origin').branch = 'origin';
  for (let i = 0; i < queue.length; i++) {
    const parent = byId.get(queue[i]);
    for (const id of children.get(parent.id) || []) {
      if (seen.has(id)) continue;
      const node = byId.get(id);
      node.branch = parent.id === 'origin' ? (node.node_type === 'topic' ? id : 'origin') : parent.branch;
      seen.add(id);
      queue.push(id);
    }
  }
  for (const node of nodes) {
    const fraction = (parseInt(node.id.split('-').at(-1).slice(0, 8), 16) || 0) / 0xffffffff;
    const slot = branches.indexOf(node.branch);
    let angle = fraction * Math.PI * 2;
    if (slot >= 0) angle = slot * Math.PI * (3 - Math.sqrt(5)) - Math.PI / 2 + (node.depth > 1 ? (fraction - .5) * 1.2 : 0);
    const radius = .46 * (1 - 2 ** -node.depth);
    node.x = .5 + radius * Math.cos(angle);
    node.y = .5 + radius * Math.sin(angle);
  }
  const agents = raw.agents.map(agent => {
    const point = byId.get(agent.current_node);
    return {...agent, position: point ? {x:point.x, y:point.y} : agent.position};
  });
  const groups = new Map();
  for (const node of nodes) {
    if (node.alias_of) continue;
    if (!groups.has(node.branch)) groups.set(node.branch, {id:node.branch, title:byId.get(node.branch)?.title, topics:0, searched:0, sources:0, attempted:0, blocked:0});
    const group = groups.get(node.branch);
    if (node.node_type === 'topic') { group.topics++; group.searched += Number(node.visits > 0); }
    else { group.sources++; group.attempted += Number(node.visits > 0); group.blocked += Number(node.blocked); }
  }
  const coverage = raw.traversal.coverage_counts || Object.fromEntries(['topics','searched','sources','attempted','blocked'].map(key => [key,[...groups.values()].reduce((sum, group) => sum + group[key], 0)]));
  const rings = raw.traversal.rings.map(ring => ({...ring, radius:.46 * (1 - 2 ** -ring.depth)}));
  return {...raw, nodes, agents, traversal:{...raw.traversal, coverage_counts:coverage, branches:[...groups.values()], rings}, adjacent};
}

function connectingPath(frame, from, to) {
  if (!frame.adjacent?.has(from) || !frame.adjacent.has(to)) return [];
  const paths = new Map([[from, [from]]]), queue = [from];
  for (let i = 0; i < queue.length; i++) {
    const id = queue[i];
    if (id === to) return paths.get(id);
    for (const next of frame.adjacent.get(id)) {
      if (paths.has(next)) continue;
      paths.set(next, [...paths.get(id), next]);
      queue.push(next);
    }
  }
  return [];
}

function pheromoneColor(value) {
  return `hsl(${210 - 180 * Math.min(1, Math.max(0, value) / 2)} 85% 65%)`;
}

function drawTraversalSignals(frame, nodeMap, w, h) {
  ctx.save();
  const agent = frame.agents.find(item => item.agent_id === state.selectedAgent) || frame.agents[0];
  if (state.showRoutes && agent) {
    const route = frame.pheromone_routes.find(item => item.agent_id === agent.agent_id);
    const visits = route?.nodes || [];
    ctx.strokeStyle = colorFor(agent);
    ctx.globalAlpha = .55;
    ctx.lineWidth = 2;
    for (let i = 1; i < visits.length; i++) {
      const path = connectingPath(frame, visits[i - 1], visits[i]);
      ctx.beginPath();
      path.forEach((id, index) => { const [x, y] = xy(nodeMap.get(id), w, h); index ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
      ctx.stroke();
    }
  }
  for (const item of frame.agents) {
    const path = connectingPath(frame, item.current_node, item.target_node);
    if (!path.length) continue;
    ctx.strokeStyle = colorFor(item);
    ctx.globalAlpha = .85;
    ctx.setLineDash([4, 5]);
    ctx.beginPath();
    path.forEach((id, index) => { const [x, y] = xy(nodeMap.get(id), w, h); index ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
    const [x, y] = xy(nodeMap.get(item.target_node), w, h);
    ctx.strokeRect(x - 8, y - 8, 16, 16);
    ctx.setLineDash([]);
  }
  if (state.showPheromone) {
    ctx.globalAlpha = 1;
    for (const node of frame.nodes) {
      const value = Number(frame.pheromone[node.id] || 0);
      if (value <= 0) continue;
      const [x, y] = xy(node, w, h);
      ctx.strokeStyle = pheromoneColor(value);
      ctx.lineWidth = 1 + Math.min(4, value * 2);
      ctx.beginPath(); ctx.arc(x, y, 9 + Math.min(10, value * 5), 0, Math.PI * 2); ctx.stroke();
      if (node.id === state.selectedPointId) {
        ctx.fillStyle = ctx.strokeStyle;
        ctx.font = '11px monospace';
        ctx.fillText(`τ ${value.toFixed(3)}`, x + 12, y - 14);
      }
    }
  }
  ctx.restore();
}

function fallbackFrame(i=0){ return {seq:i, round:0, step:0, kind:'idle', agent_id:null, status:'frontier', evidence_strength:0, coverage:0, reason:'', nodes:[], edges:[], regions:[], search_boundary:null, bridge_links:[], pheromone_routes:[], vector_axes:{x:'稳定布局 X',y:'稳定布局 Y'}, pheromone:{}, agents:[], proposals:[], frontier:0, bridges:0, unknown_boundary:0, goal:''}; }
function normalizedFrame(raw, index){ const f = {...fallbackFrame(index), ...raw}; f.seq = Number.isFinite(f.seq)?f.seq:index; f.agents = Array.isArray(f.agents)?f.agents:[]; f.nodes=Array.isArray(f.nodes)?f.nodes:[]; f.edges=Array.isArray(f.edges)?f.edges:[]; f.regions=Array.isArray(f.regions)?f.regions:[]; f.bridge_links=Array.isArray(f.bridge_links)?f.bridge_links:[]; f.pheromone_routes=Array.isArray(f.pheromone_routes)?f.pheromone_routes:[]; f.pheromone=f.pheromone||{}; return f; }

function colorFor(agent){
  if (agent?.role === 'walker') {
    const index = Number(String(agent.agent_id || '1').match(/\d+/)?.[0] || 1) - 1;
    return ['#71e4dc', '#a68aff', '#f1d38a', '#f08cb8'][index % 4];
  }
  return ROLE_COLORS[agent?.role] || ROLE_COLORS.scout;
}
function resizeCanvas() {
  const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
  const rect = canvas.getBoundingClientRect();
  const width = Math.round(rect.width * dpr), height = Math.round(rect.height * dpr);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}
function xy(p,w,h){ return [p.x*w, p.y*h]; }
function drawTraversalRings(frame, w, h) {
  if (!frame.traversal) return;
  ctx.save();
  ctx.font = '10px DM Mono, monospace';
  for (const ring of frame.traversal.rings) {
    const boundary = ring.depth === frame.traversal.wave;
    ctx.beginPath();
    ctx.ellipse(w / 2, h / 2, w * ring.radius, h * ring.radius, 0, 0, Math.PI * 2);
    ctx.strokeStyle = boundary ? '#71e4dc' : '#7385a9';
    ctx.globalAlpha = boundary ? .7 : .28;
    ctx.lineWidth = boundary ? 2 : 1;
    ctx.setLineDash(boundary ? [9, 5] : [3, 7]);
    ctx.stroke();
    ctx.fillStyle = '#a8bfdc';
    ctx.fillText(`D${ring.depth}`, w / 2 + 5, h / 2 - h * ring.radius + 13);
  }
  ctx.globalAlpha = 1;
  ctx.fillStyle = '#fff';
  ctx.fillText('D0 · 原点', w / 2 + 9, h / 2 - 9);
  ctx.restore();
}
function regionPolygon(region) {
  if (region.polygon?.length > 2) return region.polygon;
  const center = region.center || {x:.5, y:.45};
  return Array.from({length:6}, (_, i) => ({
    x:Math.max(.02, Math.min(.98, center.x + .19 * Math.cos(i * Math.PI / 3))),
    y:Math.max(.12, Math.min(.88, center.y + .29 * Math.sin(i * Math.PI / 3)))
  }));
}
function drawTraversalLabels(frame, w, h) {
  if (!frame.traversal) return;
  ctx.save();
  ctx.font = '10px sans-serif';
  ctx.fillStyle = '#bbcbe2';
  for (const node of frame.nodes) {
    if (node.node_type !== 'topic' || !node.depth) continue;
    if (frame.nodes.length > 60 && node.depth > 1 && node.id !== state.selectedPointId) continue;
    const [x, y] = xy(node, w, h);
    let label = node.title;
    while (ctx.measureText(label).width > 108 && label.length > 2) label = label.slice(0, -2);
    if (label !== node.title) label += '…';
    ctx.fillText(label, Math.max(6, Math.min(x + 8, w - 115)), y + 18);
  }
  ctx.restore();
}
function drawOutwardMoves(frame, nodeMap, w, h) {
  if (!frame.traversal) return;
  ctx.save();
  ctx.strokeStyle = '#a68aff';
  ctx.fillStyle = '#a68aff';
  ctx.lineWidth = 2;
  for (const node of frame.nodes) {
    const parent = nodeMap.get(node.move_parent);
    if (!node.move || !parent) continue;
    if (!state.showOutward && node.depth > 1 && node.id !== state.selectedPointId && node.move_parent !== state.selectedPointId) continue;
    const [x1, y1] = xy(parent, w, h);
    const [x2, y2] = xy(node, w, h);
    const angle = Math.atan2(y2 - y1, x2 - x1);
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - 11 * Math.cos(angle - .4), y2 - 11 * Math.sin(angle - .4));
    ctx.lineTo(x2 - 11 * Math.cos(angle + .4), y2 - 11 * Math.sin(angle + .4));
    ctx.closePath();
    ctx.fill();
  }
  ctx.restore();
}
function drawRegion(region, color, w, h) {
  ctx.save();
  ctx.beginPath();
  regionPolygon(region).forEach((point, index) => {
    const [x, y] = xy(point, w, h);
    if (index) ctx.lineTo(x, y);
    else ctx.moveTo(x, y);
  });
  ctx.closePath();
  ctx.fillStyle = color;
  ctx.globalAlpha = .13;
  ctx.fill();
  ctx.globalAlpha = .82;
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.35;
  ctx.setLineDash([6, 5]);
  ctx.stroke();
  ctx.setLineDash([]);
  if (region.unknown_boundary > 0) {
    ctx.globalAlpha = .28;
    ctx.lineWidth = 7;
    ctx.strokeStyle = '#f1d38a';
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  ctx.font = '600 11px Space Grotesk, sans-serif';
  const [labelX, labelY] = xy(region.label_position || region.center, w, h);
  const maxWidth = Math.min(220, w * .4);
  let label = region.label || region.id;
  while (ctx.measureText(label).width > maxWidth - 20 && label.length > 1) label = label.slice(0, -2) + '…';
  const width = ctx.measureText(label).width + 14;
  const left = Math.max(8, Math.min(labelX, w - width - 8));
  ctx.fillStyle = 'rgba(8,13,25,.86)';
  ctx.fillRect(left - 5, labelY - 13, width, 31);
  ctx.strokeStyle = color;
  ctx.lineWidth = 1;
  ctx.strokeRect(left - 5, labelY - 13, width, 31);
  ctx.fillStyle = color;
  ctx.fillText(label, left, labelY);
  ctx.font = '9px DM Mono, monospace';
  ctx.fillText(`e ${Number(region.vector?.evidence || 0).toFixed(2)} · n ${Number(region.vector?.novelty || 0).toFixed(2)}`, left, labelY + 13);
  ctx.restore();
}
function drawSourceRelations(frame, nodes, w, h) {
  const sources = new Map();
  for (const node of nodes) {
    for (const url of [node.source, ...(node.source_aliases || [])]) sources.set(url, node);
  }
  const relations = frame.source_relations || frame.workflow?.relations || [];
  canvas.dataset.relationCount = String(relations.length);
  canvas.dataset.regionCount = String(frame.regions.length);
  ctx.save();
  ctx.lineWidth = 1.4;
  ctx.setLineDash([3, 5]);
  for (const relation of relations) {
    const from = sources.get(relation.from), to = sources.get(relation.to);
    if (!from || !to || from.id === to.id) continue;
    const [x1, y1] = xy(from, w, h), [x2, y2] = xy(to, w, h);
    ctx.strokeStyle = relation.kind === 'challenge_evidence' ? '#f08cb8' : '#75b7ff';
    ctx.globalAlpha = .65;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  }
  ctx.restore();
}
function drawField(frame, now){
  resizeCanvas();
  const w=canvas.clientWidth, h=canvas.clientHeight; ctx.clearRect(0,0,w,h);
  const bg=ctx.createRadialGradient(w*.45,h*.45,0,w*.45,h*.45,Math.max(w,h)*.75); bg.addColorStop(0,'#101d31'); bg.addColorStop(1,'#080e19'); ctx.fillStyle=bg; ctx.fillRect(0,0,w,h);
  ctx.save(); ctx.globalAlpha=.22; ctx.strokeStyle='#33415e'; ctx.lineWidth=1; for(let x=32;x<w;x+=72){ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,h);ctx.stroke()} for(let y=32;y<h;y+=72){ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke()} ctx.restore();
  if(frame.search_boundary?.polygon?.length>2){const poly=frame.search_boundary.polygon;ctx.save();ctx.beginPath();poly.forEach((p,i)=>{const [x,y]=xy(p,w,h);i?ctx.lineTo(x,y):ctx.moveTo(x,y)});ctx.closePath();ctx.strokeStyle='#dbe7ff';ctx.globalAlpha=.78;ctx.lineWidth=2;ctx.setLineDash([11,5]);ctx.stroke();ctx.setLineDash([]);ctx.fillStyle='#dbe7ff';ctx.font='500 9px DM Mono, monospace';ctx.fillText(frame.search_boundary.label||'ACTIVE SEARCH BOUNDARY',18,42);ctx.globalAlpha=.25;ctx.strokeStyle='#71e4dc';ctx.lineWidth=6;ctx.stroke();ctx.restore();}
  drawTraversalRings(frame, w, h);
  const regionMap=new Map((frame.regions||[]).map(r=>[r.id,r]));
  const regionColor={research:'#71e4dc',evidence:'#75b7ff',validation:'#f1d38a',implementation:'#f08cb8',frontier:'#a68aff'};
  (frame.regions || []).forEach(region => drawRegion(region, regionColor[region.id] || '#71e4dc', w, h));
  ctx.save(); ctx.globalAlpha=.5;ctx.strokeStyle='#5d6c8b';ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(34,h-35);ctx.lineTo(118,h-35);ctx.stroke();ctx.beginPath();ctx.moveTo(34,h-35);ctx.lineTo(34,h-108);ctx.stroke();ctx.fillStyle='#75809b';ctx.font='9px DM Mono, monospace';ctx.fillText(frame.vector_axes?.x||'证据强度',122,h-32);ctx.fillText(frame.vector_axes?.y||'新颖度',38,h-112);ctx.restore();
  const nodes=frame.nodes||[]; const nodeMap=new Map(nodes.map(n=>[n.id,n]));
  if (!frame.traversal) (frame.pheromone_routes||[]).forEach(route=>{ const points=route.nodes?.map(id=>nodeMap.get(id)).filter(Boolean)||[]; if(points.length<2)return; ctx.save();ctx.beginPath();points.forEach((p,i)=>{const [x,y]=xy(p,w,h);i?ctx.lineTo(x,y):ctx.moveTo(x,y)});ctx.strokeStyle=route.agent_id?colorFor({role:'walker',agent_id:route.agent_id}):`rgba(113,228,220,${Math.min(.5,.14+Number(route.strength||1)*.05)})`;ctx.globalAlpha=route.agent_id?.55:1;ctx.lineWidth=3+Math.min(6,Number(route.strength||1));ctx.shadowBlur=12;ctx.shadowColor='#71e4dc';ctx.stroke();ctx.restore(); });
  if (!frame.traversal) Object.entries(frame.pheromone||{}).forEach(([id,val])=>{ const n=nodeMap.get(id); if(!n)return; const [x,y]=xy(n,w,h); const radius=22+Math.min(90,Number(val)*22); const g=ctx.createRadialGradient(x,y,0,x,y,radius); g.addColorStop(0,`rgba(113,228,220,${Math.min(.34,.08+Number(val)*.04)})`); g.addColorStop(1,'rgba(113,228,220,0)'); ctx.fillStyle=g; ctx.beginPath();ctx.arc(x,y,radius,0,Math.PI*2);ctx.fill(); });
  (frame.bridge_links||[]).forEach(link=>{const a=regionMap.get(link.from),b=regionMap.get(link.to);if(!a||!b)return;const [x1,y1]=xy(a.center,w,h),[x2,y2]=xy(b.center,w,h);const bend=(x2-x1)*.22;ctx.save();ctx.beginPath();ctx.moveTo(x1,y1);ctx.bezierCurveTo(x1+bend,y1-34,x2-bend,y2+34,x2,y2);ctx.strokeStyle=link.status==='committed'?'#a68aff':'#f1d38a';ctx.globalAlpha=link.status==='committed'?.92:.66;ctx.lineWidth=link.status==='committed'?2.5:1.5;ctx.setLineDash(link.status==='committed'?[]:[5,6]);ctx.shadowBlur=12;ctx.shadowColor=ctx.strokeStyle;ctx.stroke();ctx.setLineDash([]);const t=.52,tx=(1-t)**3*x1+3*(1-t)**2*t*(x1+bend)+3*(1-t)*t*t*(x2-bend)+t**3*x2,ty=(1-t)**3*y1+3*(1-t)**2*t*(y1-34)+3*(1-t)*t*t*(y2+34)+t**3*y2;ctx.fillStyle=ctx.strokeStyle;ctx.beginPath();ctx.moveTo(tx,ty);ctx.lineTo(tx-7,ty-4);ctx.lineTo(tx-3,ty+5);ctx.closePath();ctx.fill();ctx.font='9px DM Mono, monospace';ctx.fillText(link.status==='committed'?'BRIDGE ✓':'BRIDGE ?',tx+8,ty+3);ctx.restore();});
  ctx.save(); ctx.setLineDash([4,6]); (frame.edges||[]).forEach(e=>{const a=nodeMap.get(e.from),b=nodeMap.get(e.to);if(!a||!b)return;const [x1,y1]=xy(a,w,h),[x2,y2]=xy(b,w,h);ctx.strokeStyle=e.kind==='bridge'?'rgba(166,138,255,.8)':'rgba(113,228,220,.44)';ctx.lineWidth=e.kind==='bridge'?2:1;ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke()});ctx.restore();
  if (!frame.traversal) drawSourceRelations(frame, nodes, w, h);
  drawOutwardMoves(frame, nodeMap, w, h);
  if (frame.traversal) drawTraversalSignals(frame, nodeMap, w, h);
  nodes.forEach(n=>{const [x,y]=xy(n,w,h);const selected=n.id===state.selectedPointId;const r=n.kind==='frontier'?5:4;ctx.fillStyle=['verified','visited'].includes(n.status)?'#71e4dc':n.status==='blocked'||n.status==='rejected'?'#f08cb8':['outside_precision','alias'].includes(n.status)?'#7385a9':'#f1d38a';ctx.globalAlpha=n.kind==='frontier'?.72:.95;ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.fill();ctx.globalAlpha=1;ctx.strokeStyle=n.kind==='frontier'?'rgba(241,211,138,.2)':'rgba(113,228,220,.2)';ctx.beginPath();ctx.arc(x,y,r+6,0,Math.PI*2);ctx.stroke();if(selected){ctx.save();ctx.strokeStyle='#fff';ctx.lineWidth=1.5;ctx.shadowBlur=18;ctx.shadowColor='#fff';ctx.beginPath();ctx.arc(x,y,13+Math.sin(now/180)*2,0,Math.PI*2);ctx.stroke();ctx.restore();ctx.fillStyle='#fff';ctx.font='500 9px DM Mono, monospace';ctx.fillText(n.id,x+10,y+4)}});
  (frame.agents||[]).forEach(a=>{ const [x,y]=xy(a.position||{x:.5,y:.5},w,h); const c=colorFor(a); const active=a.agent_id===state.selectedAgent; const pulse=active?Math.sin(now/220)*2:0; ctx.save(); ctx.shadowBlur=active?24:13;ctx.shadowColor=c;ctx.fillStyle=c;ctx.beginPath();ctx.arc(x,y,active?6.5:5,0,Math.PI*2);ctx.fill();ctx.shadowBlur=0;ctx.strokeStyle=c;ctx.globalAlpha=.38;ctx.lineWidth=1;ctx.beginPath();ctx.arc(x,y,13+pulse,0,Math.PI*2);ctx.stroke(); if(active){ctx.globalAlpha=.22;ctx.beginPath();ctx.arc(x,y,24+pulse,0,Math.PI*2);ctx.stroke()} ctx.restore(); if(frame.traversal||active||a.status==='moving'){ctx.fillStyle='#dce5fa';ctx.font='10px DM Mono, monospace';ctx.fillText(a.agent_id,x+12,y-10)} });
  drawTraversalLabels(frame, w, h);
  if(frame.active_position){ const [x,y]=xy(frame.active_position,w,h); $('coordX').textContent=(x/w).toFixed(2); $('coordY').textContent=(y/h).toFixed(2); }
}
