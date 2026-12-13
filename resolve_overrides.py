#!/usr/bin/env python3
"""Apply explicit DOI decisions to an augmented registry, preserving prior stages."""
import argparse, collections, hashlib, html, json, re, time
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import quote
import requests

def doi(s):
    return re.sub(r'^(https?://(dx\.)?doi\.org/|doi:\s*)','',s or '',flags=re.I).strip().lower()
def clean(s):
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', s or '')).split())
def write(path, rows):
    tmp=path.with_suffix('.tmp'); tmp.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8'); tmp.replace(path)
def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('directory',type=Path); p.add_argument('--refresh',action='store_true'); a=p.parse_args(); b=a.directory
    rows=[json.loads(l) for l in (b/'registry-augmented.jsonl').read_text().splitlines() if l.strip()]
    overrides=json.loads((b/'overrides.json').read_text()); ids={r['id'] for r in rows}
    if len(ids)!=len(rows) or set(overrides)-ids: raise ValueError('Duplicate registry IDs or unknown override keys')
    cache=b/'cache'/'overrides'; cache.mkdir(parents=True,exist_ok=True); session=requests.Session(); session.headers['User-Agent']='BibliographicCorpus/3.0'
    def get(url,params=None):
        key=hashlib.sha256(json.dumps([url,params],sort_keys=True).encode()).hexdigest(); f=cache/(key+'.json')
        if f.exists() and not a.refresh: return json.loads(f.read_text())
        for i in range(3):
            try:
                res=session.get(url,params=params,timeout=45); res.raise_for_status(); data=res.json(); f.write_text(json.dumps(data,ensure_ascii=False)); time.sleep(.5); return data
            except requests.RequestException as e:
                if i==2 or (e.response is not None and e.response.status_code not in (429,500,502,503,504)): raise
                time.sleep(2**(i+1))
    audit=[]
    for r in rows:
        k=r['id']
        if k not in overrides: continue
        d=doi(overrides[k]); event={'id':k,'doi':d,'errors':[]}; audit.append(event)
        if r['status']=='resolved' and doi(r.get('doi'))!=d:
            event['status']='existing_identity_conflict'; continue
        try:
            cr=get('https://api.crossref.org/works/'+quote(d,safe='/'))['message']
            if doi(cr.get('DOI'))!=d or not cr.get('title'): raise ValueError('Crossref identity mismatch')
        except (requests.RequestException,ValueError,KeyError) as e:
            event.update(status='verification_failed',error=str(e)); continue
        year=(cr.get('published',{}).get('date-parts') or [[None]])[0][0]
        r.update(status='resolved',doi='https://doi.org/'+d,resolved_title=cr['title'][0],resolved_year=year,authors=[(' '.join(filter(None,[x.get('given'),x.get('family')])) or x.get('name','')) for x in cr.get('author',[])],identity_source='manual_override_crossref',identity_provenance={'previous_status':r['status'],'previous_candidates':r.get('candidates',[]),'crossref_type':cr.get('type'),'container_title':cr.get('container-title',[]),'verified_at':datetime.now(timezone.utc).isoformat()})
        event['status']='resolved'; event['title']=r['resolved_title']
        if not r.get('abstract'):
            text=''; source=None; meta={}
            try:
                ep=get('https://www.ebi.ac.uk/europepmc/webservices/rest/search',{'query':f'DOI:"{d}"','resultType':'core','format':'json','pageSize':10})
                matches=[m for m in ep.get('resultList',{}).get('result',[]) if doi(m.get('doi'))==d and clean(m.get('abstractText'))]; texts={clean(m['abstractText']) for m in matches}
                if len(texts)==1: text=texts.pop(); source='EuropePMC'; meta={'pmid':matches[0].get('pmid')}
                elif len(texts)>1: event['errors'].append('EuropePMC conflicting abstracts')
            except (requests.RequestException,ValueError) as e: event['errors'].append('EuropePMC: '+str(e))
            if not text:
                try:
                    w=get('https://api.openalex.org/works/https://doi.org/'+quote(d,safe='/'))
                    if doi(w.get('doi'))==d:
                        idx=w.get('abstract_inverted_index') or {}; text=' '.join(word for _,word in sorted((pos,word) for word,positions in idx.items() for pos in positions)); source='OpenAlex'; meta={'openalex_id':w.get('id')}
                except (requests.RequestException,ValueError) as e: event['errors'].append('OpenAlex: '+str(e))
            if not text: text=clean(cr.get('abstract')); source='Crossref'; meta={}
            if text: r.update(abstract=text,abstract_source=source,abstract_provenance=dict(meta,doi=d,sha256=hashlib.sha256(text.encode()).hexdigest(),processed_at=datetime.now(timezone.utc).isoformat()))
        event['abstract_available']=bool(r.get('abstract')); print(k,event['status'],event['abstract_available'],flush=True)
    abstracts=[dict(id=r['id'],lecture=r['lecture'],text=r['abstract'],source=r.get('abstract_source'),doi=r.get('doi'),provenance=r.get('abstract_provenance')) for r in rows if r['status']=='resolved' and r.get('abstract')]
    write(b/'registry-overrides.jsonl',rows); write(b/'abstracts-overrides.jsonl',abstracts); write(b/'override-audit.jsonl',audit); write(b/'review-overrides.jsonl',[r for r in rows if r['status']!='resolved'])
    report=dict(entries=len(rows),status=dict(collections.Counter(r['status'] for r in rows)),abstracts=len(abstracts),coverage_by_lecture=dict(sorted(collections.Counter(r['lecture'] for r in abstracts).items())),override_status=dict(collections.Counter(e['status'] for e in audit)))
    (b/'override-report.json').write_text(json.dumps(report,indent=2)+'\n'); print(json.dumps(report,indent=2))
if __name__=='__main__': main()

