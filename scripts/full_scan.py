#!/usr/bin/env python3
"""Deterministic coverage ledger and batch validation. Semantic selection is done by Hermes.
No external LLM credentials or arbitrary "top 10" limit required."""
import argparse, hashlib, json, math
from pathlib import Path
from source_identity import valid_sha
from screen_roi import validate_roi
from brand_profile import active,configured,clip_brand,bind_job,validate_job,require_repo

WINDOW=300
CONTEXT=30
BATCH_SIZE=10
MAX_BATCHES=256

def read(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def write(p,x): Path(p).write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')

def windows(transcript_path):
    raw=Path(transcript_path).read_bytes()
    t=json.loads(raw); duration=float(t['duration'])
    if not math.isfinite(duration) or duration<=0:raise ValueError('Invalid source duration')
    segments=t['segments']
    cores=[]
    for k,a in enumerate(range(0,math.ceil(duration),WINDOW),1):
        b=min(a+WINDOW,duration); c=max(0,a-CONTEXT); d=min(duration,b+CONTEXT)
        ss=[{'id':i+1,'start':s['start'],'end':s['end'],'text':s['text']} for i,s in enumerate(segments) if s['end']>c and s['start']<d]
        cores.append(dict(window_id=k,start=a,end=b,context_start=c,context_end=d,segments=ss))
    return dict(source_url=t.get('video_url'),source_sha256=t.get('source_sha256'),duration=duration,transcript_sha256=hashlib.sha256(raw).hexdigest(),window_seconds=WINDOW,context_seconds=CONTEXT,windows=cores)

def template(transcript_path):
    w=windows(transcript_path)
    return dict(transcript_sha256=w['transcript_sha256'],duration=w['duration'],
        windows=[dict(window_id=x['window_id'],start=x['start'],end=x['end'],status='pending',summary='',candidates=[]) for x in w['windows']])

def build_job(transcript_path, decisions_path, source_tag, job_id, existing_path=None, layout='full'):
    """Hermes supplies semantic decisions only; derive all technical coverage fields."""
    w=windows(transcript_path); decisions=read(decisions_path); dur=w['duration']; profile=active()
    if configured() and w.get('source_url'):
        from source_identity import parse_endpoint
        parse_endpoint(w['source_url'],profile['repository'])
    if decisions.get('transcript_sha256')!=w['transcript_sha256']:raise ValueError('Review refers to a different transcript')
    if w.get('source_url') and '/releases/download/' in w['source_url'] and f'/releases/download/{source_tag}/source.mp4' not in w['source_url']:raise ValueError('Source tag does not match transcript')
    if len(decisions.get('windows',[]))!=len(w['windows']):raise ValueError('Every window must be reviewed')
    previous_manifest=read(existing_path) if existing_path else {}
    if previous_manifest.get('video_url') and w.get('source_url') and previous_manifest['video_url']!=w['source_url']:raise ValueError('Existing manifest belongs to a different source URL')
    if previous_manifest.get('source_sha256') and w.get('source_sha256') and previous_manifest['source_sha256']!=w['source_sha256']:raise ValueError('Existing manifest belongs to different source bytes')
    existing=previous_manifest.get('clips',[])
    prior=[dict(start=c['start'],end=c['end'],title=c.get('title','')) for c in existing]
    offset=max((int(c.get('index',i)) for i,c in enumerate(existing,1)),default=0)
    clips=[]; ledger=[]
    for core,decision in zip(w['windows'],decisions['windows']):
        i=core['window_id']
        if decision.get('window_id')!=i or decision.get('status')!='reviewed' or not str(decision.get('summary','')).strip():raise ValueError(f'Window {i} not reviewed')
        candidates=decision.get('candidates',[])
        if not isinstance(candidates,list):raise ValueError('candidates must be a list')
        for c in candidates:
            a,b=float(c['start']),float(c['end'])
            if not any(x['end']>a and x['start']<b for x in core['segments']):raise ValueError(f'Clip without speech in window {i}')
            if not str(c.get('reason','')).strip():raise ValueError('Candidate needs editorial reason')
            clips.append(dict(start=round(a,2),end=round(b,2),title=c['title'],reason=c['reason'],window_id=i,
                caption=c.get('caption',c['reason']),hashtags=c.get('hashtags',profile['hashtags']),
                style='pro',layout=c.get('layout',layout),**(clip_brand(profile) if configured() else {**clip_brand(profile),'series':c.get('series',profile['series'])}),legal_notice=bool(c.get('legal_notice',False)),subtitles=[],
                **({'screen_roi':validate_roi(c['screen_roi'])} if c.get('screen_roi') is not None else {}),
                **({'visual_ids':c['visual_ids']} if c.get('visual_ids') else {})))
        ledger.append(dict(window_id=i,start=core['start'],end=core['end'],status='reviewed',summary=decision['summary'],selected_count=len(candidates),**({'visual_followups':decision['visual_followups']} if decision.get('visual_followups') else {})))
    clips.sort(key=lambda c:c['start'])
    review=dict(duration=dur,transcript_sha256=w['transcript_sha256'],window_seconds=WINDOW,context_seconds=CONTEXT,existing_count=len(prior),existing=prior,windows=ledger)
    if not clips: return dict(status='no_new_clips',review=review)
    job=dict(job_id=job_id,operation='scan_cut',source_tag=source_tag,aspect='vertical',clip_offset=offset,refresh_subtitles=True,subtitle_model='medium',review=review,clips=clips)
    if w.get('source_sha256'):
        if not valid_sha(w['source_sha256']):raise ValueError('Invalid source SHA256')
        job['source_sha256']=w['source_sha256']
    bind_job(job);validate_job(job);validate_review(job)
    return job


def validate_review(job):
    if job.get('aspect')!='vertical' or job.get('refresh_subtitles') is not True or job.get('subtitle_model')!='medium':raise ValueError('Full Scan HQ requires vertical + fresh medium ASR')
    if 'source_sha256' in job and not valid_sha(job['source_sha256']):raise ValueError('Invalid source SHA256')
    r=job['review']; duration=float(r['duration'])
    if not math.isfinite(duration) or duration<=0:raise ValueError('Invalid duration')
    if not isinstance(r.get('transcript_sha256'),str) or len(r['transcript_sha256'])!=64:raise ValueError('Missing transcript fingerprint')
    if r.get('window_seconds')!=WINDOW or r.get('context_seconds',CONTEXT)!=CONTEXT:raise ValueError('Unexpected window/context size')
    ledger=r['windows']; n=math.ceil(duration/WINDOW)
    if len(ledger)!=n:raise ValueError(f'Missing review windows: expected {n}')
    counts={i:0 for i in range(1,n+1)}
    prior=[]
    for i,w in enumerate(ledger,1):
        if w['window_id']!=i or abs(float(w['start'])-(i-1)*WINDOW)>.01 or abs(float(w['end'])-min(i*WINDOW,duration))>.01 or w['status']!='reviewed' or not str(w.get('summary','')).strip():
            raise ValueError(f'Incomplete coverage at window {i}')
    def interval(c):
        a,b=float(c['start']),float(c['end'])
        if not (math.isfinite(a) and math.isfinite(b) and 0<=a<b<=duration+.1):raise ValueError('Invalid source interval')
        return a,b
    existing=r.get('existing',[])
    for c in existing:prior.append(interval(c))
    clips=job['clips']
    if not clips:raise ValueError('No candidates. Record a no-clip review without render.')
    previous=-1
    for k,c in enumerate(clips,1):
        a,b=interval(c)
        if c.get('style')!='pro' or c.get('layout') not in ('full','screen'):raise ValueError('Full Scan HQ requires Pro full/screen layout')
        if c.get('screen_roi') is not None:
            if c.get('layout')!='screen':raise ValueError('Custom screen_roi requires screen layout')
            validate_roi(c['screen_roi'])
        if a<previous:raise ValueError('Sort clips chronologically')
        previous=a
        if not 12<=b-a<=180 or not str(c.get('title','')).strip() or not str(c.get('reason','')).strip():raise ValueError(f'Invalid candidate {k}')
        if c.get('window_id')!=min(n,int((a+b)/2//WINDOW)+1):raise ValueError(f'Incorrect owning window, candidate {k}')
        counts[c['window_id']]+=1
        if any(max(0,min(b,y)-max(a,x))/min(b-a,y-x)>.25 for x,y in prior):raise ValueError(f'Duplicate candidate {k}')
        prior.append((a,b))
    for w in ledger:
        if w.get('selected_count')!=counts[w['window_id']]:raise ValueError(f"Count mismatch window {w['window_id']}")
    if r.get('existing_count')!=len(existing):raise ValueError('Existing count mismatch')
    return counts

def batches(job):
    validate_job(job)
    clips=job.get('clips',[])
    if not 1<=len(clips)<=BATCH_SIZE*MAX_BATCHES:raise ValueError('Split larger plans into multiple runs (10 per render batch)')
    if job['operation']=='scan_cut':validate_review(job)
    if 'clip_indices' in job:
        from retry_plan import indices
        indices(job)
        if job['operation']!='cut' or not valid_sha(job.get('parent_plan_sha256')):raise ValueError('Sparse indices require a validated retry job')
    base=int(job.get('clip_offset',0))
    if not 0<=base<=1000000:raise ValueError('Invalid clip offset')
    rows=[]
    multi=len(clips)>BATCH_SIZE
    for i in range(0,len(clips),BATCH_SIZE):
        batch=i//BATCH_SIZE+1
        name=job['job_id'] if not multi else f"{job['job_id'][:58]}-b{batch:03d}"
        rows.append(dict(job_id=name,offset=i,index_offset=base+i,count=min(BATCH_SIZE,len(clips)-i),artifact=f"clips-{name}"))
    return {'include':rows}

if __name__=='__main__':
    parser=argparse.ArgumentParser(); sub=parser.add_subparsers(dest='cmd',required=True)
    p=sub.add_parser('windows');p.add_argument('transcript');p.add_argument('out');p.add_argument('--template')
    p=sub.add_parser('build');p.add_argument('transcript');p.add_argument('decisions');p.add_argument('out');p.add_argument('--source-tag',required=True);p.add_argument('--job-id',required=True);p.add_argument('--existing-manifest');p.add_argument('--layout',choices=['screen','full'],default='full')
    p=sub.add_parser('validate');p.add_argument('job')
    args=parser.parse_args()
    if args.cmd=='windows':
        write(args.out,windows(args.transcript))
        if args.template:write(args.template,template(args.transcript))
    elif args.cmd=='build':
        result=build_job(args.transcript,args.decisions,args.source_tag,args.job_id,args.existing_manifest,args.layout)
        write(args.out,result);print('Selected',len(result.get('clips',[])),'new clips')
    else:print(json.dumps(batches(read(args.job)),ensure_ascii=False))

