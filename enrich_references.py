#!/usr/bin/env python3
"""Resolve course bibliography; preserve original records and cache API responses."""
import argparse, collections, difflib, hashlib, html, json, os, re, time, unicodedata
from pathlib import Path
from urllib.parse import quote
import requests
import bibtexparser

def norm(s):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKD', s.casefold()).encode('ascii','ignore').decode()))
def sim(a,b):
    return difflib.SequenceMatcher(None,norm(a),norm(b)).ratio()
def abstract(w):
    idx=w.get('abstract_inverted_index') or {}
    return ' '.join(word for _,word in sorted((p,word) for word,ps in idx.items() for p in ps)) or None

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('bib',type=Path); p.add_argument('--out',type=Path,default=Path('wolfers-landmark-ideas')); p.add_argument('--email',default=os.getenv('CROSSREF_EMAIL','')); p.add_argument('--parse-only',action='store_true'); a=p.parse_args()
    raw=a.bib.read_bytes(); db=bibtexparser.loads(raw.decode('utf-8')); out=a.out; out.mkdir(parents=True,exist_ok=True); cache=out/'cache'; cache.mkdir(exist_ok=True)
    source=out/'references.bib'
    if source.exists() and source.read_bytes()!=raw: raise SystemExit('Output contains a different source bibliography')
    source.write_bytes(raw)
    session=requests.Session(); session.headers['User-Agent']='BibliographicCorpus/1.0'+(' (mailto:'+a.email+')' if a.email else '')
    def get(url,params=None):
        params=dict(params or {}); key=hashlib.sha256(json.dumps([url,params],sort_keys=True).encode()).hexdigest(); f=cache/(key+'.json')
        if f.exists(): return json.loads(f.read_text())
        if 'openalex.org' in url and os.getenv('OPENALEX_API_KEY'): params['api_key']=os.environ['OPENALEX_API_KEY']
        if 'crossref.org' in url and a.email: params['mailto']=a.email
        for i in range(4):
            try:
                r=session.get(url,params=params,timeout=40)
                if r.status_code==404: return {}
                r.raise_for_status(); data=r.json(); f.write_text(json.dumps(data,ensure_ascii=False)); time.sleep(.3); return data
            except requests.RequestException as e:
                if i==3: raise
                time.sleep(2**i)
    records=[]; enriched=[]
    for e in db.entries:
        key=e['ID']; m=re.search(r'(\d{4})L(\d+)([CO])(\d+)$',key); year,lecture,kind,num=m.groups(); title=e['title'].strip('{}'); surname=e['author'].split(' and ')[0]; surname=norm(surname).split()[-1]
        rec=dict(id=key,lecture=int(lecture),reading_type=kind,reading_number=int(num),source_year=int(year),source_title=title,source=e,status='not_attempted',abstract=None); new=dict(e,year=year)
        def score(w):
            t=sim(title,w.get('title') or ''); y=w.get('publication_year'); authors=w.get('authorships') or []; name=norm(authors[0]['author'].get('display_name','')) if authors else ''; author_ok=surname in name.split(); return t,author_ok,y is not None and abs(y-int(year))<=1
        try:
            if not a.parse_only:
                doi_match=re.search(r'doi\.org/(10\.[^\s]+)',e.get('url','')); doi=doi_match.group(1) if doi_match else None
                candidates=[]
                if doi:
                    w=get('https://api.openalex.org/works/https://doi.org/'+quote(doi,safe='/')); candidates=[w] if w.get('id') else []
                if not candidates:
                    candidates=get('https://api.openalex.org/works',{'search':title,'per_page':10}).get('results',[])
                ranked=sorted([(score(w),w) for w in candidates],key=lambda x:(all(x[0][1:]),x[0][0]),reverse=True)
                rec['candidates']=[dict(id=w.get('id'),doi=w.get('doi'),title=w.get('title'),year=w.get('publication_year'),title_similarity=s[0],author_match=s[1],year_match=s[2]) for s,w in ranked]
                valid=[(s,w) for s,w in ranked if s[0]>=.90 and all(s[1:])]
                if len(valid)==1 or (len(valid)>1 and valid[0][0][0]-valid[1][0][0]>=.05):
                    s,w=valid[0]; rec.update(status='resolved',openalex_id=w['id'],doi=w.get('doi'),resolved_title=w.get('title'),resolved_year=w.get('publication_year'),authors=[x['author']['display_name'] for x in w.get('authorships',[])],open_access=w.get('open_access'),best_oa_location=w.get('best_oa_location'),abstract=abstract(w),abstract_source='OpenAlex' if abstract(w) else None)
                    if rec['doi']:
                        d=rec['doi'].removeprefix('https://doi.org/'); new['doi']=d
                        try:
                            cr=get('https://api.crossref.org/works/'+quote(d,safe='/')).get('message',{}); rec['crossref']=cr
                            if not rec['abstract'] and cr.get('abstract'):
                                rec['abstract']=html.unescape(re.sub(r'<[^>]+>',' ',cr['abstract'])); rec['abstract_source']='Crossref'
                        except requests.RequestException as exc: rec['crossref_error']=str(exc).split('?')[0]
                    if rec['authors']: new['author']=' and '.join(rec['authors'])
                    new['title']=rec['resolved_title']; new['year']=str(rec['resolved_year'])
                else: rec['status']='review_required' if ranked else 'unresolved'
        except requests.RequestException as exc: rec.update(status='api_error',error=type(exc).__name__,
            http_status=(
                exc.response.status_code
                if exc.response is not None
                else None
            ))
        records.append(rec); enriched.append(new); print(key,rec['status'], 'abstract' if rec['abstract'] else '')
    def jsonl(name,rows): (out/name).write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8')
    jsonl('registry.jsonl',records); jsonl('abstracts.jsonl',[dict(id=r['id'],lecture=r['lecture'],text=r['abstract'],source=r['abstract_source']) for r in records if r['status']=='resolved' and r['abstract']]); jsonl('review.jsonl',[r for r in records if r['status']!='resolved']); db.entries=enriched; (out/'references-enriched.bib').write_text(bibtexparser.dumps(db),encoding='utf-8'); report=dict(source_sha256=hashlib.sha256(raw).hexdigest(),entries=len(records),status=dict(collections.Counter(r['status'] for r in records)),abstracts=sum(bool(r['abstract']) for r in records),threshold=.90,ambiguity_margin=.05); (out/'resolution-report.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2))
if __name__=='__main__': main()
