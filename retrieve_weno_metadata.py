import json, time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

out = Path('artifacts/weno_research_live_2026-10-20-expanded')
out.mkdir(parents=True, exist_ok=True)
queries = [
    'weighted essentially non-oscillatory WENO',
    'WENO-Z TENO WCNS HWENO CWENO',
    'WENO compressible turbulence fluid',
    'WENO unstructured mesh adaptive order',
    'WENO positivity well balanced entropy MHD multiphase',
    'WENO machine learning neural network',
]

def get_json(url):
    req = Request(url, headers={'User-Agent':'WENO-literature-research/1.0 (mailto:research@example.org)'})
    with urlopen(req, timeout=30) as f:
        return json.loads(f.read().decode('utf-8'))

crossref=[]
for q in queries:
    url='https://api.crossref.org/works?'+urlencode({'query.bibliographic':q,'rows':100,'select':'DOI,title,author,published,container-title,type,URL'})
    try:
        data=get_json(url)
        for item in data.get('message',{}).get('items',[]):
            crossref.append({'query':q,'doi':item.get('DOI'),'title':(item.get('title') or [''])[0],'authors':item.get('author',[]),'published':item.get('published',{}),'venue':(item.get('container-title') or [''])[0],'type':item.get('type'),'url':item.get('URL')})
    except Exception as e:
        crossref.append({'query':q,'error':str(e)})
    time.sleep(0.2)

openalex=[]
for q in queries:
    url='https://api.openalex.org/works?'+urlencode({'search':q,'per-page':100,'select':'id,doi,title,publication_year,authorships,primary_location,type,cited_by_count'})
    try:
        data=get_json(url)
        for item in data.get('results',[]):
            openalex.append({'query':q,'id':item.get('id'),'doi':item.get('doi'),'title':item.get('title'),'year':item.get('publication_year'),'authorships':item.get('authorships',[]),'location':item.get('primary_location'),'type':item.get('type'),'cited_by_count':item.get('cited_by_count')})
    except Exception as e:
        openalex.append({'query':q,'error':str(e)})
    time.sleep(0.2)

for name,data in [('crossref_raw.json',crossref),('openalex_raw.json',openalex)]:
    (out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')

def norm(s):
    return ''.join(ch.lower() for ch in (s or '') if ch.isalnum())

def unique(rows):
    seen=set(); out=[]
    for x in rows:
        if 'error' in x: continue
        key=norm(x.get('doi') or x.get('title'))
        if key and key not in seen:
            seen.add(key); out.append(x)
    return out
summary={
 'queries':queries,
 'crossref_raw_count':len(crossref),
 'crossref_unique_count':len(unique(crossref)),
 'openalex_raw_count':len(openalex),
 'openalex_unique_count':len(unique(openalex)),
 'crossref_unique':unique(crossref),
 'openalex_unique':unique(openalex),
}
(out/'metadata_retrieval_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:summary[k] for k in ['crossref_raw_count','crossref_unique_count','openalex_raw_count','openalex_unique_count']},ensure_ascii=False))
