import json
from collections import Counter
from pathlib import Path
from search_domain import AgentState, CandidateBatch, DomainComponent, Observation, Option, SearchLedger, SwarmCoordinator, SwarmSearchEngine, vectorize_goal

ROOT=Path('artifacts/weno_research_live_2026-10-20-expanded')
CATALOG=json.loads((ROOT/'metadata_citation_catalog_run_full'/'catalog.json').read_text(encoding='utf-8'))
COMPONENT_IDS=['foundations','weights','families','meshes','structure','applications','computing','learning','frontier']
SEED=42; PHEROMONE_DECAY=.92; AGENT_COUNT=4
BUDGETS=[1200,2400,4800]
GOAL_KW=dict(open_world=True,bridge_required=False,fluid_mechanics_only=True,as_of='2026-10-21')
OBL=['WENO foundations','nonlinear weight design','alternative WENO families','unstructured and adaptive meshes','physical constraints','fluid applications','performance and scalability','machine learning and recent directions']
bycomp={x:[y for y in CATALOG if y['component']==x] for x in COMPONENT_IDS}; byid={'weno-'+str(x['id']):x for x in CATALOG}
def make_run(budget):
    components=[DomainComponent(x,x,bounded=False) for x in COMPONENT_IDS]
    goal=vectorize_goal('open-world WENO literature exploration',OBL,GOAL_KW,root_component='foundations')
    def gen(c,start,count):
        items=bycomp[c.component_id]
        return CandidateBatch([Option('weno-'+str(x['id']),c.component_id,str(x['title']),vector={'year':float(x.get('year') or 0),'metadata_candidate':1},actions=['retrieve','metadata_extract'],expected_gain=.8,uncertainty=.4,cost=1,evidence_refs=[str(x.get('url') or '')]) for x in items[start:start+count]],exhausted=start+count>=len(items))
    def exe(o,g):
        if o.kind=='boundary_probe': return Observation(False,['unknown literature boundary'],.2,'probe did not yield a validated source')
        x=byid[o.option_id]; return Observation(True,[o.component_id,str(x['title'])],.9,'metadata candidate')
    ledger=SearchLedger(goal,components)
    agents=[AgentState(f'scout-{i}',exploration_rate=.5) for i in 'abcd']
    coord=SwarmCoordinator(ledger,agents,seed=SEED,pheromone_decay=PHEROMONE_DECAY)
    rounds=budget//AGENT_COUNT
    engine=SwarmSearchEngine(ledger,{x:gen for x in COMPONENT_IDS},exe,coord,max_rounds=rounds,max_steps=budget)
    report=engine.run(); status=Counter(ledger.status.values()); kinds=Counter(x.kind for x in ledger.options.values())
    ordinary_verified=sum(1 for oid,st in ledger.status.items() if st=='verified' and ledger.options[oid].kind!='boundary_probe')
    probe_blocked=sum(1 for oid,st in ledger.status.items() if st=='blocked' and ledger.options[oid].kind=='boundary_probe')
    useful_steps=ordinary_verified # metadata sources validated; boundary probes gave no new source
    return {'budget':budget,'max_rounds':rounds,'steps':report.steps,'rounds':report.rounds,'stop_reason':report.stop_reason,'ordinary_verified':ordinary_verified,'boundary_probes':kinds.get('boundary_probe',0),'probe_blocked':probe_blocked,'frontier_remaining':sum(v=='frontier' for v in ledger.status.values()),'options_total':len(ledger.options),'useful_steps':useful_steps,'useful_step_rate':useful_steps/max(1,report.steps),'blocked_rate':probe_blocked/max(1,report.steps),'pheromone_nodes':len(coord.pheromone),'visited_nodes':len(coord.visit_density)}

results=[make_run(b) for b in BUDGETS]
for i,x in enumerate(results):
    if i==0: x['delta_budget']=x['budget']; x['delta_useful_steps']=x['useful_steps']; x['delta_frontier_reduction']=0
    else:
        prev=results[i-1]; x['delta_budget']=x['budget']-prev['budget']; x['delta_useful_steps']=x['useful_steps']-prev['useful_steps']; x['delta_frontier_reduction']=prev['frontier_remaining']-x['frontier_remaining']; x['marginal_useful_rate']=x['delta_useful_steps']/max(1,x['delta_budget']); x['marginal_frontier_rate']=x['delta_frontier_reduction']/max(1,x['delta_budget'])
out=ROOT/'budget_sweep'; out.mkdir(parents=True,exist_ok=True); (out/'results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(results,ensure_ascii=False))
