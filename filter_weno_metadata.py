import json, re
from pathlib import Path
root=Path('artifacts/weno_research_live_2026-10-20-expanded')
cr=json.loads((root/'crossref_raw.json').read_text(encoding='utf-8'))
ox=json.loads((root/'openalex_raw.json').read_text(encoding='utf-8'))
terms=re.compile(r'\b(weno|eno|teno|wcns|hweno|cweno|weno-z|weno-m|weno-js|weno-ao|thinc|bvd)\b',re.I)
fluid=re.compile(r'(hyperbolic|conservation law|compressible|incompressible|turbulence|fluid|shallow water|mhd|multiphase|mesh|shock|advection|euler|navier|aero|parabolic|pde)',re.I)
def norm(s): return re.sub(r'[^a-z0-9]','', (s or '').lower())
rows=[]
for x in cr:
    title=x.get('title','')
    if 'error' not in x and terms.search(title) and fluid.search(title):
        rows.append({'source':'crossref','doi':x.get('doi'),'title':title,'year':(x.get('published',{}).get('date-parts') or [[None]])[0][0],'venue':x.get('venue'),'url':x.get('url'),'query':x.get('query')})
for x in ox:
    title=x.get('title','')
    if 'error' not in x and terms.search(title) and fluid.search(title):
        rows.append({'source':'openalex','doi':(x.get('doi') or '').replace('https://doi.org/',''),'title':title,'year':x.get('year'),'venue':((x.get('location') or {}).get('source') or {}).get('display_name'),'url':x.get('doi') or x.get('id'),'query':x.get('query'),'cited_by_count':x.get('cited_by_count')})
seen={}; merged=[]
for x in rows:
    key=norm(x.get('doi')) or norm(x.get('title'))
    if not key: continue
    if key not in seen: seen[key]=x; merged.append(x)
    else:
        old=seen[key]
        if old.get('source')!='crossref' and x.get('source')=='crossref':
            old.update(x); old['source']='crossref+openalex'
        elif old.get('source')=='crossref': old['source']='crossref+openalex'
(root/'metadata_weno_fluid_candidates.json').write_text(json.dumps(merged,ensure_ascii=False,indent=2),encoding='utf-8')
summary={'title_term_filtered':len(rows),'deduped_fluid_weno_candidates':len(merged),'years':sorted({x.get('year') for x in merged if x.get('year')})}
(root/'metadata_weno_fluid_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summary,ensure_ascii=False))
