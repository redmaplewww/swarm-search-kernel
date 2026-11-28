import json
from pathlib import Path
import run_weno_citation_catalog as seeded
from search_domain import DomainComponent, SearchEngine, SearchLedger
base=seeded.base
root=Path('artifacts/weno_research_live_2026-10-20-expanded')
components=[DomainComponent(c.component_id,c.label,bounded=c.bounded,metadata=dict(c.metadata)) for c in base.COMPONENTS]
goal=base.build_goal()
ledger=SearchLedger(goal, components)
generators={c.component_id:base.source_generator for c in components}
events=[]
report=SearchEngine(ledger,generators,base.executor,bridge_generator=base.bridge_generator,max_steps=1000,widening_constant=2.0,widening_alpha=0.5,checkpoint=root/'metadata_citation_catalog_run_full'/'ledger.json',event_sink=events.append).run()
out=root/'metadata_citation_catalog_run_full'; out.mkdir(parents=True,exist_ok=True)
ledger.save(out/'ledger.json')
(out/'catalog.json').write_text(json.dumps(base.SOURCES,ensure_ascii=False,indent=2),encoding='utf-8')
(out/'events.json').write_text(json.dumps(events,ensure_ascii=False,indent=2),encoding='utf-8')
(out/'report.json').write_text(json.dumps(report.to_dict(),ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'catalog_sources':len(base.SOURCES),'events':len(events),'steps':report.steps,'verified':report.verified_options,'frontier_remaining':report.frontier_remaining,'blocked':report.blocked_options,'stop_reason':report.stop_reason,'coverage':report.coverage},ensure_ascii=False))
