import json, re, time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
root=Path('artifacts/weno_research_live_2026-10-20-expanded')
seeds=[
 'Weighted Essentially Non-Oscillatory Schemes Liu Osher Chan',
 'Efficient Implementation of Weighted ENO Schemes Jiang Shu',
 'An Improved WENO Scheme WENO-Z Borges',
 'Mapped WENO Schemes Henrick Aslam Powers',
 'Targeted ENO Schemes Fu Hu Adams',
 'Hermite WENO Schemes Qiu Shu',
 'Weighted Compact Nonlinear Schemes Deng Zhang',
 'WENO schemes adaptive order Balsara Garain Shu',
]
def get(url):
    req=Request(url,headers={'User-Agent':'WENO-literature-research/1.0'})
    with urlopen(req,timeout=30) as f:return json.loads(f.read().decode())
term=re.compile(r'\b(weno|eno|teno|wcns|hweno|cweno|thinc|bvd)\b',re.I)
fluid=re.compile(r'(hyperbolic|conservation|compressible|fluid|turbulence|mesh|shock|euler|mhd|shallow|multiphase|advection)',re.I)
allrows=[]; seed_meta=[]
for q in seeds:
    data=get('https://api.openalex.org/works?'+urlencode({'search':q,'per-page':5,'select':'id,doi,title,publication_year,cited_by_count'}))
    top=data.get('results',[])
    seed_meta.append({'query':q,'matches':top})
    for seed in top[:2]:
        wid=(seed.get('id') or '').rsplit('/',1)[-1]
        if not wid: continue
        try:
            cited=get('https://api.openalex.org/works?'+urlencode({'filter':'cites:'+wid,'per-page':50,'select':'id,doi,title,publication_year,primary_location,cited_by_count'}))
            for x in cited.get('results',[]):
                title=x.get('title') or ''
                if term.search(title) and fluid.search(title):
                    loc=x.get('primary_location') or {}
                    src=loc.get('source') or {}
                    allrows.append({'seed_query':q,'seed_id':seed.get('id'),'id':x.get('id'),'doi':x.get('doi'),'title':title,'year':x.get('publication_year'),'venue':src.get('display_name'),'url':x.get('doi') or x.get('id'),'cited_by_count':x.get('cited_by_count')})
        except Exception as e:
            allrows.append({'seed_query':q,'error':str(e)})
        time.sleep(.15)
seen=set(); unique=[]
for x in allrows:
    if 'error' in x: continue
    key=(x.get('doi') or '').lower() or re.sub(r'[^a-z0-9]','',(x.get('title') or '').lower())
    if key and key not in seen:seen.add(key);unique.append(x)
(root/'openalex_citation_seeds.json').write_text(json.dumps(seed_meta,ensure_ascii=False,indent=2),encoding='utf-8')
(root/'openalex_citation_expansion.json').write_text(json.dumps(unique,ensure_ascii=False,indent=2),encoding='utf-8')
summary={'seed_queries':len(seeds),'raw_filtered_citations':len(allrows),'unique_citation_candidates':len(unique),'years':sorted({x.get('year') for x in unique if x.get('year')})}
(root/'openalex_citation_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summary,ensure_ascii=False))
