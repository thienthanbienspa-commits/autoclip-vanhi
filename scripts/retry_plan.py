"""Make an exact-index retry from verified technical QA reports, without rereading video."""
import argparse
import hashlib
import json
from pathlib import Path
from source_identity import valid_sha

def plan_digest(job):
    return hashlib.sha256(json.dumps(job,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()

def root_plan(job):
    parent=job.get('parent_plan_sha256')
    if parent is not None and not valid_sha(parent):raise ValueError('Invalid parent plan fingerprint')
    return parent or plan_digest(job)

def indices(job):
    n=len(job['clips'])
    values=job.get('clip_indices')
    if values is None:
        base=job.get('clip_offset',0)
        if type(base) is not int or not 0<=base<=1000000:raise ValueError('Invalid clip offset')
        values=list(range(base+1,base+n+1))
    if not isinstance(values,list) or len(values)!=n or any(type(x) is not int or not 1<=x<=1002560 for x in values) or values!=sorted(set(values)):
        raise ValueError('Clip indices must be unique, ordered and match plan')
    return values

def make_retry(job,reports,job_id):
    if job.get('operation') not in ('scan_cut','cut'):raise ValueError('Expected original cut plan')
    plan=root_plan(job); ids=indices(job); expected=set(ids); done=set()
    source=job.get('source_sha256')
    for r in reports:
        if not r.get("checked"):continue # Failed before any clip could be verified.
        if r.get('plan_sha256')!=plan:raise ValueError('QA report refers to another plan')
        if not valid_sha(r.get('source_sha256')):raise ValueError('QA report lacks source fingerprint')
        if source and source!=r['source_sha256']:raise ValueError('QA source fingerprint mismatch')
        source=r['source_sha256']
        for item in r.get('checked',[]):
            i=item.get('index')
            if i in expected and item.get('passed') is True and valid_sha(item.get('sha256')):
                done.add(i)
    missing=[i for i in ids if i not in done]
    if not missing:return dict(status='complete',checked=len(done),missing=[])
    retry={k:v for k,v in job.items() if k not in ('job_id','operation','review','clips','clip_offset','clip_indices','parent_plan_sha256')}
    retry.update(job_id=job_id,operation='cut',parent_plan_sha256=plan,clip_indices=missing,clips=[c for i,c in zip(ids,job['clips']) if i in missing])
    if source:retry['source_sha256']=source
    return retry

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('job');p.add_argument('out');p.add_argument('--job-id',required=True);p.add_argument('--qa',nargs='*',default=[])
    a=p.parse_args();job=json.loads(Path(a.job).read_text());reports=[json.loads(Path(x).read_text()) for x in a.qa]
    result=make_retry(job,reports,a.job_id)
    Path(a.out).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps({'remaining':len(result.get('clips',[])),'indices':result.get('clip_indices',[])}))
