import json, re, hashlib
from pathlib import Path
import weno_research as base
root=Path('artifacts/weno_research_live_2026-10-20-expanded')
meta=json.loads((root/'metadata_weno_fluid_candidates.json').read_text(encoding='utf-8'))
cite=json.loads((root/'openalex_citation_expansion.json').read_text(encoding='utf-8'))

def norm(s): return re.sub(r'[^a-z0-9]','',(s or '').lower())
def component(title):
    t=title.lower()
    if any(k in t for k in ['machine learning','neural','deep learning','data-driven','learned']): return 'learning'
    if any(k in t for k in ['gpu','tensor','high performance','parallel','acceleration']): return 'computing'
    if any(k in t for k in ['unstructured','mesh','triangular','tetrahedral','ale','ader','finite element','point cloud','meshfree']): return 'meshes'
    if any(k in t for k in ['positivity','well-balanced','well balanced','entropy','mhd','multiphase','multicomponent','shallow water','divergence-free','divergence free']): return 'structure'
    if any(k in t for k in ['turbulence','dns','les','aeroacoustic','boundary layer','reacting','detonation','ocean','atmosphere']): return 'applications'
    if any(k in t for k in ['teno','wcns','hweno','cweno','adaptive order','multi-level','multilevel','compact','thinc','bvd']): return 'families'
    if any(k in t for k in ['smoothness','indicator','weight','weno-z','weno-m','weno-js','weno-nip','weno-ns','weno-zn','weno-zq','weno-p','dissipation']): return 'weights'
    return 'foundations'
known_titles={norm(x['title']) for x in base.SOURCES}; known_urls={norm(x['url']) for x in base.SOURCES}; added=[]
def add(x, origin):
    title=x.get('title') or ''; url=x.get('url') or ''
    if not title or norm(title) in known_titles or (url and norm(url) in known_urls): return
    year=x.get('year') or 0
    try: year=int(year)
    except: return
    if not year:return
    key=x.get('doi') or x.get('id') or title
    ident='meta_'+hashlib.sha1(key.encode()).hexdigest()[:12]
    item={'id':ident,'component':component(title),'title':title,'authors':'Crossref/OpenAlex metadata candidate','year':year,'venue':x.get('venue') or 'metadata index','url':url,'contribution':f'Metadata candidate surfaced by {origin}; full text not yet read.','metadata_source':origin,'cited_by_count':x.get('cited_by_count')}
    added.append(item); known_titles.add(norm(title)); known_urls.add(norm(url))
for x in meta:add(x,'Crossref/OpenAlex search')
for x in cite:add(x,'OpenAlex citation expansion')
base.SOURCES.extend(added)
report=base.run(root/'metadata_citation_catalog_run')
(root/'metadata_citation_manifest.json').write_text(json.dumps({'base_catalog':len(base.SOURCES)-len(added),'new_candidates':len(added),'total_catalog':len(base.SOURCES),'report':report,'added':added},ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'new_candidates':len(added),'total_catalog':len(base.SOURCES),'steps':report['steps'],'verified':report['verified_options'],'frontier_remaining':report['frontier_remaining'],'stop_reason':report['stop_reason']},ensure_ascii=False))
