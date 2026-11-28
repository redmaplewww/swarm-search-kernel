import json, os, re, html
from collections import Counter
base='artifacts/weno_strategy_campaign_20000_epoch2'
ck=json.load(open(os.path.join(base,'campaign_checkpoint.json'),encoding='utf-8'))
rounds=ck.get('rounds',[])
# fallback route mapping from campaign result rounds
cr=json.load(open(os.path.join(base,'campaign_results.json'),encoding='utf-8'))
rounds=cr.get('rounds',[])
full={x.get('strategy_id'):x for x in ck.get('full_results',[])}
quick={x.get('strategy_id'):x for x in ck.get('quick_results',[])}
items=[]
for i,g in enumerate(ck['generated']):
    sid=g['strategy_id']; q=quick.get(sid); f=full.get(sid)
    ev=f or q or {}
    rr=rounds[min(i//8,len(rounds)-1)] if rounds else {}
    items.append({
      'id':sid,'family':g.get('family',''),'eps':g.get('epsilon'), 'p':g.get('power'), 'cfl':g.get('cfl'),
      'scenario':g.get('scenario',''),'probe':g.get('probe_index',i),
      'route':rr.get('route','unknown'),'cycle':rr.get('route_cycle',-1),
      'status':'full' if f else ('quick' if q else 'generated'),
      'objective':ev.get('objective'), 'order':ev.get('observed_order'),
      'l1':ev.get('l1_n160'), 'runtime':ev.get('runtime_seconds')
    })
# compact JSON
payload=json.dumps(items,separators=(',',':'),ensure_ascii=False)
outdir = os.environ.get("WENO_VIZ_DIR", os.path.join("artifacts", "weno_visualizer"))
os.makedirs(outdir,exist_ok=True)
out=os.path.join(outdir,'weno-search-space.html')
frag='''<div id="weno-space" aria-label="WENO候选搜索空间可视化">
<style>
#weno-space{font-family:system-ui,sans-serif;color:var(--foreground);font-size:var(--font-size-base);}
#weno-space .viz-controls{display:flex;flex-wrap:wrap;gap:10px;align-items:end;margin-bottom:8px}
#weno-space label{display:flex;flex-direction:column;gap:3px;color:var(--muted-foreground);font-size:12px}
#weno-space select{min-width:120px}
#weno-space .summary{display:flex;flex-wrap:wrap;gap:14px;margin:6px 0 10px;color:var(--muted-foreground);font-size:12px}
#weno-space .summary b{color:var(--foreground)}
#weno-space canvas{display:block;width:100%;height:420px;border:1px solid var(--border);background:var(--background)}
#weno-space .legend{display:flex;flex-wrap:wrap;gap:10px;margin:7px 0;font-size:12px;color:var(--muted-foreground)}
#weno-space .dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px}
#weno-space table{width:100%;border-collapse:collapse;font-size:11px}
#weno-space th,#weno-space td{padding:4px 6px;border-bottom:1px solid var(--border);text-align:left;white-space:nowrap}
#weno-space th{color:var(--muted-foreground);font-weight:500}
#weno-space .small{font-size:11px;color:var(--muted-foreground)}
</style>
<div class="viz-controls">
<label>格式族<select id="fam"><option value="all">全部</option></select></label>
<label>场景<select id="scen"><option value="all">全部</option></select></label>
<label>路线<select id="route"><option value="all">全部</option></select></label>
<label>状态<select id="status"><option value="all">全部</option><option value="full">高保真</option><option value="quick">低保真</option><option value="generated">仅生成</option></select></label>
</div>
<div class="summary" aria-live="polite"><span>候选 <b id="n">—</b></span><span>高保真 <b id="nf">—</b></span><span>低保真 <b id="nq">—</b></span><span>当前最佳目标 <b id="best">—</b></span></div>
<canvas id="plot" role="img" aria-label="候选探针索引与目标值散点图"></canvas>
<div class="legend"><span><i class="dot" style="background:var(--viz-series-1)"></i>JS</span><span><i class="dot" style="background:var(--viz-series-2)"></i>Z</span><span><i class="dot" style="background:var(--viz-series-3)"></i>MZ</span><span><i class="dot" style="background:var(--viz-series-4)"></i>TENO5</span><span>横轴：探针索引；纵轴：目标值（越低越好）；圆点大小：评估层级</span></div>
<div class="small">下表显示当前筛选结果中目标值最优的 30 个候选；图中保留全部候选。</div>
<div style="overflow:auto;max-height:300px"><table><thead><tr><th>候选</th><th>族</th><th>ε</th><th>p</th><th>CFL</th><th>场景</th><th>路线</th><th>状态</th><th>目标</th><th>阶</th></tr></thead><tbody id="rows"></tbody></table></div>
<script>
const DATA=__DATA__;
const root=document.getElementById('weno-space'), fam=root.querySelector('#fam'), scen=root.querySelector('#scen'), route=root.querySelector('#route'), status=root.querySelector('#status');
const colors={'JS':'var(--viz-series-1)','Z':'var(--viz-series-2)','MZ':'var(--viz-series-3)','TENO5':'var(--viz-series-4)'};
const uniq=(a)=>[...new Set(a.filter(x=>x!==undefined&&x!==''))].sort();
for(const x of uniq(DATA.map(d=>d.family))) fam.insertAdjacentHTML('beforeend',`<option>${x}</option>`);
for(const x of uniq(DATA.map(d=>d.scenario))) scen.insertAdjacentHTML('beforeend',`<option>${x}</option>`);
for(const x of uniq(DATA.map(d=>d.route))) route.insertAdjacentHTML('beforeend',`<option>${x}</option>`);
function filtered(){return DATA.filter(d=>(fam.value==='all'||d.family===fam.value)&&(scen.value==='all'||d.scenario===scen.value)&&(route.value==='all'||d.route===route.value)&&(status.value==='all'||d.status===status.value));}
function draw(){const a=filtered(), c=root.querySelector('#plot'), r=c.getBoundingClientRect(), dpr=devicePixelRatio||1; c.width=r.width*dpr;c.height=420*dpr;const g=c.getContext('2d');g.scale(dpr,dpr);const W=r.width,H=420,pad={l:56,r:18,t:18,b:38};g.clearRect(0,0,W,H);const xs=a.map(d=>d.probe), ys=a.filter(d=>d.objective!==null).map(d=>d.objective);const xmin=Math.min(...xs,0), xmax=Math.max(...xs,1), ymin=ys.length?Math.min(...ys):-1,ymax=ys.length?Math.max(...ys):1;const sx=x=>pad.l+(x-xmin)/(xmax-xmin||1)*(W-pad.l-pad.r), sy=y=>pad.t+(ymax-y)/(ymax-ymin||1)*(H-pad.t-pad.b);g.strokeStyle=getComputedStyle(root).getPropertyValue('--border');g.fillStyle=getComputedStyle(root).getPropertyValue('--muted-foreground');g.font='11px system-ui';g.beginPath();g.moveTo(pad.l,pad.t);g.lineTo(pad.l,H-pad.b);g.lineTo(W-pad.r,H-pad.b);g.stroke();for(let i=0;i<5;i++){let v=ymin+(ymax-ymin)*i/4, yy=sy(v);g.globalAlpha=.35;g.beginPath();g.moveTo(pad.l,yy);g.lineTo(W-pad.r,yy);g.stroke();g.globalAlpha=1;g.fillText(v.toExponential(2),4,yy+4)}g.fillText('探针索引',W/2-25,H-8);g.save();g.translate(13,H/2);g.rotate(-Math.PI/2);g.fillText('目标值（越低越好）',0,0);g.restore();for(const d of a){const x=sx(d.probe), y=d.objective===null?H-pad.b-3:sy(d.objective);g.globalAlpha=d.status==='full'?0.9:d.status==='quick'?.55:.25;g.fillStyle=colors[d.family]||'var(--viz-series-5)';g.beginPath();g.arc(x,y,d.status==='full'?3.5:d.status==='quick'?2.5:1.6,0,Math.PI*2);g.fill();}const best=a.filter(d=>d.objective!==null).sort((u,v)=>u.objective-v.objective)[0];root.querySelector('#n').textContent=a.length.toLocaleString();root.querySelector('#nf').textContent=a.filter(d=>d.status==='full').length.toLocaleString();root.querySelector('#nq').textContent=a.filter(d=>d.status==='quick').length.toLocaleString();root.querySelector('#best').textContent=best?best.objective.toFixed(5):'—';const tb=root.querySelector('#rows');tb.innerHTML='';for(const d of a.filter(d=>d.objective!==null).sort((u,v)=>u.objective-v.objective).slice(0,30)){const tr=document.createElement('tr');tr.innerHTML=`<td>${d.id}</td><td>${d.family}</td><td>${d.eps}</td><td>${d.p}</td><td>${d.cfl.toFixed(4)}</td><td>${d.scenario}</td><td>${d.route}</td><td>${d.status}</td><td>${d.objective.toFixed(5)}</td><td>${d.order==null?'—':d.order.toFixed(3)}</td>`;tb.appendChild(tr)}}
for(const el of [fam,scen,route,status])el.addEventListener('change',draw);new ResizeObserver(draw).observe(root.querySelector('#plot'));draw();
</script></div>'''.replace('__DATA__',payload)
open(out,'w',encoding='utf-8').write(frag)
print(out, len(items), len(frag))
