import json
from pathlib import Path
from search_domain import AgentState, CandidateBatch, DomainComponent, Observation, Option, SearchLedger, SwarmCoordinator, SwarmSearchEngine, vectorize_goal
ROOT=Path('artifacts/weno_research_live_2026-10-20-expanded'); CATALOG=json.loads((ROOT/'metadata_citation_catalog_run_full'/'catalog.json').read_text(encoding='utf-8'))
COMPONENT_IDS=['foundations','weights','families','meshes','structure','applications','computing','learning','frontier']
COMPONENTS=[DomainComponent(x,x,bounded=False) for x in COMPONENT_IDS]
GOAL=vectorize_goal('open-world WENO literature exploration',['WENO foundations','nonlinear weight design','alternative WENO families','unstructured and adaptive meshes','physical constraints','fluid applications','performance and scalability','machine learning and recent directions'],{'open_world':True,'bridge_required':False,'fluid_mechanics_only':True,'as_of':'2026-10-20'},root_component='foundations')
bycomp={x:[y for y in CATALOG if y['component']==x] for x in COMPONENT_IDS}; byid={'weno-'+str(x['id']):x for x in CATALOG}
def gen(c,start,count):
    items=bycomp[c.component_id]; return CandidateBatch([Option('weno-'+str(x['id']),c.component_id,str(x['title']),vector={'year':float(x.get('year') or 0),'metadata_candidate':1},actions=['retrieve','metadata_extract'],expected_gain=.8,uncertainty=.4,cost=1,evidence_refs=[str(x.get('url') or '')]) for x in items[start:start+count]],exhausted=start+count>=len(items))
def exe(o,g):
    if o.kind=='boundary_probe': return Observation(False,['unknown literature boundary'],.2,'probe did not yield a validated source')
    x=byid[o.option_id]; return Observation(True,[o.component_id,str(x['title'])],.9,'metadata candidate')
ledger=SearchLedger(GOAL,COMPONENTS); coord=SwarmCoordinator(ledger,[AgentState('scout-a',exploration_rate=.5),AgentState('scout-b',exploration_rate=.5),AgentState('scout-c',exploration_rate=.5),AgentState('scout-d',exploration_rate=.5)],seed=42)
engine=SwarmSearchEngine(ledger,{x:gen for x in COMPONENT_IDS},exe,coord,max_rounds=50,max_steps=300); report=engine.run(); out=ROOT/'swarm_open_world_run'; out.mkdir(parents=True,exist_ok=True); ledger.save(out/'ledger.json'); coord.save(out/'coordinator.json'); (out/'report.json').write_text(json.dumps(report.to_dict(),ensure_ascii=False,indent=2),encoding='utf-8'); print(json.dumps({'steps':report.steps,'rounds':report.rounds,'stop_reason':report.stop_reason,'visited_nodes':report.visited_nodes,'pheromone_nodes':report.pheromone_nodes,'frontier_remaining':sum(v=='frontier' for v in ledger.status.values()),'unbounded_components':sum(not c.bounded for c in ledger.components.values())},ensure_ascii=False))
