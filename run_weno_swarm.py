import json
from pathlib import Path
from search_domain import (AgentState, CandidateBatch, DomainComponent, Observation, Option,
    SearchLedger, SwarmCoordinator, SwarmSearchEngine, vectorize_goal)

ROOT=Path('artifacts/weno_research_live_2026-10-20-expanded')
CATALOG=json.loads((ROOT/'metadata_citation_catalog_run_full'/'catalog.json').read_text(encoding='utf-8'))
COMPONENTS=[
    DomainComponent('foundations','foundations and order analysis',bounded=True),
    DomainComponent('weights','nonlinear weights and smoothness indicators',bounded=True),
    DomainComponent('families','TENO, WCNS, HWENO and adaptive-order families',bounded=True),
    DomainComponent('meshes','unstructured meshes, AMR, ALE and high-dimensional methods',bounded=True),
    DomainComponent('structure','positivity, well-balancing, entropy, MHD and interfaces',bounded=True),
    DomainComponent('applications','fluid-mechanics applications and dissipation control',bounded=True),
    DomainComponent('computing','GPU, HPC and tensorized implementations',bounded=True),
    DomainComponent('learning','machine learning and recent directions',bounded=True),
    DomainComponent('frontier','2025-2026 frontier directions',bounded=True),
]
GOAL=vectorize_goal('comprehensively map WENO-family methods for fluid mechanics through 2026',[
    'WENO foundations','nonlinear weight design','alternative WENO families','unstructured and adaptive meshes',
    'physical constraints','fluid applications','performance and scalability','machine learning and recent directions'],
    {'open_world':True,'bridge_required':True,'fluid_mechanics_only':True,'as_of':'2026-10-20'},root_component='foundations')

def generate(component,start,count):
    items=[x for x in CATALOG if x['component']==component.component_id]
    opts=[]
    for item in items[start:start+count]:
        opts.append(Option(option_id='weno-'+str(item['id']),component_id=component.component_id,title=str(item['title']),
            vector={'year':float(item.get('year') or 0.0),'metadata_candidate':1.0},actions=['retrieve','metadata_extract','deduplicate'],
            expected_gain=0.9 if int(item.get('year') or 0)>=2020 else 0.75,uncertainty=0.35,cost=1.0,
            evidence_refs=[str(item.get('url') or '')]))
    return CandidateBatch(opts,exhausted=start+count>=len(items))

obligation={
 'foundations':'WENO foundations','weights':'nonlinear weight design','families':'alternative WENO families',
 'meshes':'unstructured and adaptive meshes','structure':'physical constraints','applications':'fluid applications',
 'computing':'performance and scalability','learning':'machine learning and recent directions','frontier':'machine learning and recent directions'}
by_id={'weno-'+str(x['id']):x for x in CATALOG}
def execute(option,goal):
    src=by_id[option.option_id]
    return Observation(True,[obligation[option.component_id],str(src['title']),'metadata source'],0.90,
        f"metadata candidate; source={src.get('metadata_source','curated')}; url={src.get('url','')}")

ledger=SearchLedger(GOAL,COMPONENTS)
coordinator=SwarmCoordinator(ledger,[AgentState('scout-foundations',role='foundations'),AgentState('scout-weights',role='weights'),AgentState('scout-structure',role='structure'),AgentState('scout-frontier',role='frontier')],seed=42,pheromone_decay=0.92)
engine=SwarmSearchEngine(ledger,{c.component_id:generate for c in COMPONENTS},execute,coordinator,max_rounds=200,max_steps=1000)
report=engine.run()
out=ROOT/'swarm_catalog_run'; out.mkdir(parents=True,exist_ok=True)
ledger.save(out/'ledger.json'); coordinator.save(out/'coordinator.json'); (out/'report.json').write_text(json.dumps(report.to_dict(),ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'catalog_sources':len(CATALOG),'steps':report.steps,'rounds':report.rounds,'stop_reason':report.stop_reason,'committed_proposals':len(report.committed_proposals),'pending_proposals':len(report.pending_proposals),'visited_nodes':report.visited_nodes,'pheromone_nodes':report.pheromone_nodes,'domain_version':report.domain_version,'goal_version':report.goal_version},ensure_ascii=False))
