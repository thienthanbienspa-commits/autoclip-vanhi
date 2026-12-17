#!/usr/bin/env python3
"""Private durable metadata catalog. No video upload or publishing; local queries only."""
from __future__ import annotations
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from contextlib import contextmanager
from source_identity import valid_sha,sha256_file
from retry_plan import root_plan,indices
from full_scan import batches

DEFAULT=Path(__file__).resolve().parent.parent/'catalog/library.json'
from brand_profile import repository,require_repo,validate_job
REPOSITORY=repository()
VERSION=1

def now():return dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
def sha(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode('utf-8')).hexdigest()
def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def bounded(value,limit=240):
    if not isinstance(value,str):return ''
    return ' '.join(value.split())[:limit]
def empty(repo=REPOSITORY):
    return dict(version=VERSION,repository=repo,sources={},clips={},plans={})
def load(path):
    path=Path(path);d=read(path) if path.exists() else empty()
    if d.get('version')!=VERSION or not all(isinstance(d.get(k),dict) for k in ('sources','clips','plans')):raise ValueError('Unsupported or invalid catalog')
    require_repo(d['repository']);return d
def save(path,data):
    if all(k in data for k in ('sources','plans','clips')):require_repo(data['repository'])
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
        tmp=Path(f.name);json.dump(data,f,ensure_ascii=False,sort_keys=True,indent=2);f.write('\n')
    try:os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)
@contextmanager
def transaction(path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with Path(str(path)+'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        data=load(path);yield data;save(path,data)

def source_id(job,repo=REPOSITORY):
    tag=job.get('source_tag')
    if not isinstance(tag,str) or not re.fullmatch(r'src-[A-Za-z0-9][A-Za-z0-9._-]{0,63}',tag):raise ValueError('Invalid source tag')
    h=job.get('source_sha256')
    if h is not None and not valid_sha(h):raise ValueError('Invalid source digest')
    return 'sha256:'+h if h else 'legacy:'+sha([repo,tag])

def interval(c):
    a,b=float(c['start']),float(c['end'])
    if not (math.isfinite(a) and math.isfinite(b) and 0<=a<b and b-a<=180.1):raise ValueError('Invalid clip interval')
    return round(a,2),round(b,2)

def clip_id(sid,c):
    a,b=interval(c);return 'clip-'+sha([sid,a,b])[:24]
def revision_id(plan,index):return 'render-'+sha([plan,index])[:24]
def normalize(s):
    return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',s).casefold(),re.UNICODE))
def metadata(c):
    title=bounded(c.get('title'),180)
    if not title:raise ValueError('Catalog clip needs a title')
    idea=bounded(c.get('caption') or title,300)
    return title,idea

def register_source(data,transcript,tag,review_report=None):
    t=read(transcript);duration=float(t['duration'])
    if not math.isfinite(duration) or duration<=0:raise ValueError('Invalid source duration')
    job=dict(source_tag=tag)
    if t.get('source_sha256'):job['source_sha256']=t['source_sha256']
    sid=source_id(job,data['repository'])
    url=t.get('video_url') or ''
    if '/releases/download/' in url and url!=f"https://github.com/{data['repository']}/releases/download/{tag}/source.mp4":raise ValueError('Transcript source tag differs')
    source=data['sources'].setdefault(sid,dict(source_id=sid,tags=[],source_sha256=job.get('source_sha256'),identity='verified_hash' if job.get('source_sha256') else 'legacy_tag_unverified',registered_at=now(),run_observations=[]))
    if tag not in source['tags']:source['tags'].append(tag);source['tags'].sort()
    source['duration']=round(duration,2)
    source['transcript_sha256']=sha256_file(transcript)
    source['title']=bounded(t.get('title'),180)
    if review_report:
        report=read(review_report);r=report.get('review',{})
        if r.get('transcript_sha256')!=source['transcript_sha256']:raise ValueError('Review report transcript differs')
        windows=r.get('windows',[]);expected=math.ceil(duration/300)
        if len(windows)!=expected or any(w.get('window_id')!=i or w.get('status')!='reviewed' for i,w in enumerate(windows,1)):
            raise ValueError('Incomplete source review coverage')
        source['coverage']=dict(windows=expected,reviewed=expected,visual_followups=sum(len(w.get('visual_followups',[])) for w in windows))
        source['review_state']='reviewed'
    else:source.setdefault('review_state','prepared')
    return dict(source_id=sid,identity=source['identity'],review_state=source['review_state'])

def lookup_source(data,hash_value=None,tag=None):
    if hash_value is not None and not valid_sha(hash_value):raise ValueError('Invalid source SHA256')
    out=[]
    for s in data['sources'].values():
        if (hash_value and hash_value in (s.get('source_sha256'),s.get('observed_sha256'))) or (tag and tag in s['tags']):
            out.append({k:v for k,v in s.items() if k not in ('run_observations',)})
    return out[:20]

def register_plan(data,job):
    require_repo(data['repository']);validate_job(job)
    if job.get('operation') not in ('scan_cut','cut'):raise ValueError('Only reviewed cut plans can be registered')
    batches(job)
    plan=root_plan(job);ids=indices(job);sid=source_id(job,data['repository']);new=0;revisions=0;historical=0
    if job.get('parent_plan_sha256'):
        old=data['plans'].get(plan)
        if not old:raise ValueError('Register the original plan before a retry')
        source=data['sources'][old['source_id']]
        if job['source_tag'] not in source['tags'] or (job.get('source_sha256') and (source.get('source_sha256') or source.get('observed_sha256')) not in (None,job['source_sha256'])):
            raise ValueError('Retry source does not match original plan')
        for i,c in zip(ids,job['clips']):
            link=old['indices'].get(str(i))
            if not link or link['clip_fingerprint']!=sha(c):raise ValueError('Retry differs from registered original span/config')
        return dict(plan_sha256=plan,source_id=old['source_id'],added=0,revisions=0,historical=0,retry=True)
    src=data['sources'].setdefault(sid,dict(source_id=sid,tags=[],source_sha256=job.get('source_sha256'),identity='verified_hash' if job.get('source_sha256') else 'legacy_tag_unverified',duration=job.get('review',{}).get('duration'),registered_at=now(),run_observations=[]))
    if job['source_tag'] not in src['tags']:src['tags'].append(job['source_tag']);src['tags'].sort()
    review=job.get('review',{})
    if job['operation']=='scan_cut':
        windows=review.get('windows',[])
        src['coverage']=dict(windows=len(windows),reviewed=sum(w.get('status')=='reviewed' for w in windows),visual_followups=sum(len(w.get('visual_followups',[])) for w in windows))
        src['review_state']='reviewed' if windows and src['coverage']['reviewed']==len(windows) else 'pending'
        if valid_sha(review.get('transcript_sha256')):src['transcript_sha256']=review['transcript_sha256']
    # Preserve metadata already present in historical plans without inventing QA or archive status.
    if job.get('review',{}).get('existing'):
        for c in job['review']['existing']:
            uid=clip_id(sid,c);a,b=interval(c);title,idea=metadata(c)
            if uid not in data['clips']:
                data['clips'][uid]=dict(clip_id=uid,source_id=sid,start=a,end=b,title=title,idea=idea,
                    historical_reference=True,revisions={},registered_at=now());historical+=1
    indexmap={}
    for i,c in zip(ids,job['clips']):
        uid=clip_id(sid,c);rid=revision_id(plan,i);title,idea=metadata(c);a,b=interval(c)
        if uid not in data['clips']:
            data['clips'][uid]=dict(clip_id=uid,source_id=sid,start=a,end=b,title=title,idea=idea,historical_reference=False,revisions={},registered_at=now())
            new+=1
        row=data['clips'][uid];fingerprint=sha(c)
        indexmap[str(i)]=dict(clip_id=uid,revision_id=rid,clip_fingerprint=fingerprint)
        if rid in row['revisions']:
            if row['revisions'][rid]['clip_fingerprint']!=fingerprint:raise ValueError('Existing revision fingerprint differs')
        else:
            row['revisions'][rid]=dict(revision_id=rid,plan_sha256=plan,index=i,job_id=job['job_id'],clip_fingerprint=fingerprint,title=title,idea=idea,
                 technical='planned',editorial='pending',storage='not_archived',published=[],registered_at=now())
            revisions+=1
    old=data['plans'].get(plan)
    if old:
        if old['source_id']!=sid or old['indices']!=indexmap:raise ValueError('Original plan conflict')
    else:data['plans'][plan]=dict(source_id=sid,job_id=job['job_id'],indices=indexmap,registered_at=now(),**{k:job[k] for k in ('project_id','brand_sha256','project_repository') if k in job})
    return dict(plan_sha256=plan,source_id=sid,added=new,revisions=revisions,historical=historical,retry=False)

def match_revision(data,plan,index):
    p=data['plans'].get(plan)
    if not p:raise ValueError('Register original plan first')
    link=p['indices'].get(str(index))
    if not link:raise ValueError(f'Unknown global clip index {index}')
    clip=data['clips'][link['clip_id']]
    return clip,clip['revisions'][link['revision_id']]

def safe_file(folder,name):
    if not isinstance(name,str) or Path(name).name!=name or name in ('.','..'):raise ValueError('Invalid artifact file name')
    p=Path(folder)/name
    if not p.is_file() or p.is_symlink():raise ValueError(f'Expected artifact file missing: {name}')
    return p

def ingest_qa(data,folder,run_id,artifact_id):
    require_repo(data['repository']);folder=Path(folder)
    if not all(isinstance(x,str) and x.isdigit() for x in (run_id,artifact_id)):raise ValueError('Use numeric Actions run and artifact IDs')
    qa=read(folder/'qa.json');manifest=read(folder/'manifest.json')
    plan=qa.get('plan_sha256');source_hash=qa.get('source_sha256')
    if qa.get('version')!=2 or not valid_sha(plan) or not valid_sha(source_hash):raise ValueError('V2.1+ QA with source and plan hashes required')
    if manifest.get('plan_sha256')!=plan or manifest.get('source_sha256')!=source_hash:raise ValueError('QA/manifest identity mismatch')
    p=data['plans'].get(plan)
    if not p:raise ValueError('Register original plan first')
    if p.get('brand_sha256'):
        for k in ('brand_sha256','project_id'):
            if qa.get(k)!=p[k] or manifest.get(k)!=p[k]:raise ValueError('QA belongs to another brand revision')
    source=data['sources'][p['source_id']]
    expected_source=source.get('source_sha256') or source.get('observed_sha256')
    if expected_source and expected_source!=source_hash:raise ValueError('QA belongs to different source bytes')
    allowed_urls={f"https://github.com/{data['repository']}/releases/download/{tag}/source.mp4" for tag in source['tags']}
    if manifest.get('video_url') not in allowed_urls or qa.get('source_url')!=manifest.get('video_url'):raise ValueError('QA belongs to different source URL')
    entries={x['index']:x for x in manifest['clips']}
    checked=0;unchanged=0
    # Verify every claimed passed output before writing any catalog state.
    validated=[];seen=set()
    for item in qa.get('checked',[]):
        if item.get('passed') is not True:continue
        i=item.get('index')
        if type(i) is not int or i in seen:raise ValueError('Invalid or duplicate QA index')
        seen.add(i);clip,rev=match_revision(data,plan,i)
        ent=entries.get(i)
        if not ent or interval(ent)!=(clip['start'],clip['end']) or item.get('video')!=ent.get('video'):raise ValueError('QA clip interval/file mismatch')
        for key,field in [('sha256','video'),('post_sha256','post'),('srt_sha256','subtitles'),('raw_srt_sha256','raw_subtitles')]:
            h=item.get(key)
            if field in ('video','post') or ent.get(field):
                if not valid_sha(h) or sha256_file(safe_file(folder,ent[field]))!=h:raise ValueError(f'Checksum mismatch for clip {i} ({field})')
        proof=dict(source_sha256=source_hash,video_sha256=item['sha256'],post_sha256=item['post_sha256'],
                   srt_sha256=item.get('srt_sha256'),raw_srt_sha256=item.get('raw_srt_sha256'),
                   run_id=run_id,artifact_id=artifact_id,filename=ent['video'],seconds=item['seconds'],
                   width=item['width'],height=item['height'])
        validated.append((rev,proof,bounded(','.join(item.get('warnings',[])),240)))
    if validated and not source.get('source_sha256'):source['observed_sha256']=source_hash
    for rev,proof,warnings in validated:
        if rev.get('proof')==proof:unchanged+=1;continue
        # Re-encoding may change bytes. New bytes must be reviewed and archived again.
        old=rev.get('proof',{})
        if old.get('video_sha256') and any(old.get(k)!=proof.get(k) for k in ('video_sha256','post_sha256','srt_sha256','raw_srt_sha256')):
            rev.setdefault('previous_proofs',[]).append(dict(proof=old,editorial=rev.get('editorial'),editorial_review=rev.get('editorial_review'),archive=rev.get('archive'),published=rev.get('published',[])))
            rev['editorial']='pending';rev['storage']='not_archived';rev.pop('archive',None);rev.pop('editorial_review',None);rev['published']=[]
        rev['proof']=proof;rev['technical']='passed';rev['technical_checked_at']=now();rev['technical_warnings']=warnings
        if 'archive' not in rev:rev['storage']='temporary_artifact'
        checked+=1
    return dict(verified=checked,unchanged=unchanged,failed=len(qa.get('failed',[])))

def get_revision(data,uid,rid):
    try:return data['clips'][uid]['revisions'][rid]
    except KeyError:raise ValueError('Unknown clip or revision') from None

def editorial_review(data,uid,rid,decision,reviewer,note,confirmed=False):
    rev=get_revision(data,uid,rid)
    if decision not in ('approved','rejected','needs_revision'):raise ValueError('Invalid editorial state')
    if decision=='approved' and (rev['technical']!='passed' or not confirmed):raise ValueError('Approval needs technical pass and explicit content/visual/subtitle/privacy review')
    if not bounded(reviewer,80):raise ValueError('Reviewer required')
    rev['editorial']=decision;rev['editorial_review']=dict(reviewer=bounded(reviewer,80),note=bounded(note,240),
        reviewed_at=now(),video_sha256=rev.get('proof',{}).get('video_sha256'),confirmed=bool(confirmed))

def record_archive(data,uid,rid,file,locator,confirmed=False):
    rev=get_revision(data,uid,rid)
    if not confirmed or rev['technical']!='passed':raise ValueError('Verified file and explicitly authorized private archive required')
    if not re.fullmatch(r'[A-Za-z0-9._:/-]{1,180}',locator) or '?' in locator or '..' in locator or locator.startswith(('http:','https:','/')):raise ValueError('Use a non-secret private archive reference, not an external URL/path')
    actual=sha256_file(file)
    if actual!=rev['proof']['video_sha256']:raise ValueError('Archive file differs from QA-approved bytes')
    rev['storage']='archive_recorded';rev['archive']=dict(locator=locator,video_sha256=actual,recorded_at=now(),verification='local_file_match_user_confirmed_private_destination')

def publication_history(rev):
    return list(rev.get('published',[]))+[x for proof in rev.get('previous_proofs',[]) for x in proof.get('published',[])]

def record_publication(data,uid,rid,platform,post_id,published_at):
    rev=get_revision(data,uid,rid)
    if rev.get('editorial')!='approved' or rev.get('technical')!='passed':raise ValueError('Record publication only after QA and editorial approval')
    if platform not in ('youtube','facebook','tiktok','instagram','other'):raise ValueError('Invalid platform')
    if not re.fullmatch(r'[A-Za-z0-9._:-]{1,180}',post_id):raise ValueError('Use platform post ID, not an access token or URL')
    when=dt.datetime.fromisoformat(published_at.replace('Z','+00:00'))
    if when.tzinfo is None or when>dt.datetime.now(dt.timezone.utc):raise ValueError('Published time must be past/present and include timezone')
    for c in data['clips'].values():
        for r in c['revisions'].values():
            if any(x['platform']==platform and x['post_id']==post_id for x in publication_history(r)) and (r is not rev or not any(x['platform']==platform and x['post_id']==post_id for x in rev['published'])):raise ValueError('This publication ID already belongs to an earlier or different version')
    rec=dict(platform=platform,post_id=post_id,published_at=when.astimezone(dt.timezone.utc).isoformat(),video_sha256=rev['proof']['video_sha256'])
    if not any(x['platform']==platform and x['post_id']==post_id for x in rev['published']):rev['published'].append(rec)

def record_duplicate(data,uid,target,reviewer,reason,confirmed=False):
    if not confirmed or not bounded(reviewer,80) or not bounded(reason,240):raise ValueError('Hermes must explicitly confirm the same idea and give a reason')
    if uid==target or uid not in data['clips'] or target not in data['clips']:raise ValueError('Duplicate link needs two distinct catalog clip IDs')
    seen={uid}
    canonical=target
    while data['clips'][canonical].get('duplicate_of'):
        if canonical in seen:raise ValueError('Duplicate link cycle')
        seen.add(canonical);canonical=data['clips'][canonical]['duplicate_of']
    if canonical in seen:raise ValueError('Duplicate link cycle')
    c=data['clips'][uid]
    c['duplicate_of']=canonical;c['duplicate_review']=dict(reviewer=bounded(reviewer,80),reason=bounded(reason,240),reviewed_at=now())
    return {'duplicate_of':canonical}

def state(c):
    rs=list(c['revisions'].values())
    if any(r['published'] for r in rs):return 'published'
    if any(r['editorial']=='approved' for r in rs):return 'approved'
    if c.get('duplicate_of'):return 'confirmed_duplicate'
    if any(r['technical']=='passed' and r['editorial']=='pending' for r in rs):return 'needs_review'
    if any(r['editorial']=='needs_revision' for r in rs):return 'needs_revision'
    if any(r['editorial']=='pending' for r in rs):return 'planned'
    if rs and all(r['editorial']=='rejected' for r in rs):return 'rejected'
    if rs:return 'planned'
    return 'historical_reference'

def view(data,c,score=None):
    rs=list(c['revisions'].values());src=data['sources'][c['source_id']]
    row=dict(clip_id=c['clip_id'],source_tag=src['tags'][0],start=c['start'],end=c['end'],title=c['title'],state=state(c),
             archived=any(r['storage']=='archive_recorded' for r in rs),ever_published=any(publication_history(r) for r in rs),identity=src['identity'])
    if c.get('duplicate_of'):row['duplicate_of']=c['duplicate_of']
    if score is not None:row.update(similarity=round(score,3),idea=bounded(c.get('idea'),180))
    return row

def features(text):
    n=normalize(text)
    return n,set(n.split()),set(n[i:i+3] for i in range(max(0,len(n)-2)))
def jaccard(a,b):return len(a&b)/len(a|b) if a and b else 0.0
def similarity(a,b):
    if a[0] and a[0]==b[0]:return 1.0
    return .55*jaccard(a[1],b[1])+.45*jaccard(a[2],b[2])
def find(data,title,idea='',limit=5,threshold=.30,exclude=None):
    q=features(title);combined=features(title+' '+idea);out=[]
    for c in data['clips'].values():
        if c['clip_id']==exclude:continue
        score=max(similarity(q,features(c['title'])),similarity(combined,features(c['title']+' '+c['idea'])))
        if score>=threshold:out.append((score,c))
    out.sort(key=lambda x:(-x[0],x[1]['clip_id']))
    return [view(data,c,s) for s,c in out[:limit]]

def check_plan(data,job,limit=3,threshold=.43):
    sid=source_id(job,data['repository']);ids=indices(job);result=[];exact=0;overlap=0;possible=0
    for i,c in zip(ids,job['clips']):
        uid=clip_id(sid,c);a,b=interval(c);title,idea=metadata(c)
        if uid in data['clips']:
            exact+=1;result.append(dict(index=i,title=title,kind='same_span',matches=[view(data,data['clips'][uid],1)]));continue
        matches=[]
        for prior in data['clips'].values():
            src=data['sources'][prior['source_id']]
            same=prior['source_id']==sid
            # Legacy tags can be compared as a hint but not treated as proven identical bytes.
            tag_hint=job['source_tag'] in src['tags'] and (not job.get('source_sha256') or not src.get('source_sha256'))
            common=max(0,min(b,prior['end'])-max(a,prior['start']))/min(b-a,prior['end']-prior['start'])
            if (same or tag_hint) and common>.25:
                m=view(data,prior,common);m['identity_match']='same_source_id' if same else 'legacy_tag_hint';matches.append(m)
        if matches:
            overlap+=1;result.append(dict(index=i,title=title,kind='source_overlap',matches=sorted(matches,key=lambda m:-m['similarity'])[:limit]));continue
        matches=find(data,title,idea,limit,threshold,exclude=uid)
        if matches:possible+=1;result.append(dict(index=i,title=title,kind='possible_text_similarity',matches=matches))
    return dict(total=len(ids),exact=exact,overlap=overlap,possible=possible,no_match=len(ids)-exact-overlap-possible,matches=result,note='Lexical hints only; Hermes decides whether ideas actually duplicate.')

def stats(data):
    result=dict(sources=len(data['sources']),spans=len(data['clips']),plans=len(data['plans']),states={},archived=0,technical_pass=0,revisions=0,ever_published=0)
    for c in data['clips'].values():
        s=state(c);result['states'][s]=result['states'].get(s,0)+1
        rs=list(c['revisions'].values());result['revisions']+=len(rs)
        if any(r['technical']=='passed' for r in rs):result['technical_pass']+=1
        if any(r['storage']=='archive_recorded' for r in rs):result['archived']+=1
        if any(publication_history(r) for r in rs):result['ever_published']+=1
    result['active_publishing_drafts']=sum(d.get('status')=='proposed' for d in data.get('publishing_drafts',{}).values())
    result['proposed_posts']=sum(len(d.get('entries',[])) for d in data.get('publishing_drafts',{}).values() if d.get('status')=='proposed')
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',default=str(DEFAULT));sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('register-plan');a.add_argument('job')
    a=sub.add_parser('register-source');a.add_argument('transcript');a.add_argument('--source-tag',required=True);a.add_argument('--review-report')
    a=sub.add_parser('source-lookup');g=a.add_mutually_exclusive_group(required=True);g.add_argument('--file');g.add_argument('--sha256');g.add_argument('--tag')
    a=sub.add_parser('check-plan');a.add_argument('job');a.add_argument('--limit',type=int,default=3);a.add_argument('--threshold',type=float,default=.43);a.add_argument('--out')
    a=sub.add_parser('find');a.add_argument('title');a.add_argument('--idea',default='');a.add_argument('--limit',type=int,default=5);a.add_argument('--threshold',type=float,default=.30)
    a=sub.add_parser('list');a.add_argument('--state',choices=['planned','historical_reference','needs_review','needs_revision','rejected','approved','published','confirmed_duplicate']);a.add_argument('--source-tag');a.add_argument('--limit',type=int,default=20)
    sub.add_parser('stats')
    a=sub.add_parser('ingest-qa');a.add_argument('folder');a.add_argument('--run-id',required=True);a.add_argument('--artifact-id',required=True)
    a=sub.add_parser('review');a.add_argument('clip');a.add_argument('revision');a.add_argument('--decision',required=True);a.add_argument('--reviewer',required=True);a.add_argument('--note',default='');a.add_argument('--confirmed-review',action='store_true')
    a=sub.add_parser('archive-record');a.add_argument('clip');a.add_argument('revision');a.add_argument('file');a.add_argument('--locator',required=True);a.add_argument('--confirmed-private',action='store_true')
    a=sub.add_parser('publication-record');a.add_argument('clip');a.add_argument('revision');a.add_argument('--platform',required=True);a.add_argument('--post-id',required=True);a.add_argument('--published-at',required=True)
    a=sub.add_parser('duplicate-record');a.add_argument('clip');a.add_argument('target');a.add_argument('--reviewer',required=True);a.add_argument('--reason',required=True);a.add_argument('--confirmed-same-idea',action='store_true')
    a=sub.add_parser('detail');a.add_argument('clip')
    a=p.parse_args()
    if a.cmd in ('stats','find','list','check-plan','detail','source-lookup'):
        db=load(a.db)
        if a.cmd=='stats':r=stats(db)
        elif a.cmd=='find':r=find(db,a.title,a.idea,max(1,min(a.limit,20)),a.threshold)
        elif a.cmd=='source-lookup':r=lookup_source(db,sha256_file(a.file) if a.file else a.sha256,a.tag)
        elif a.cmd=='list':r=[view(db,c) for c in db['clips'].values() if (not a.state or state(c)==a.state) and (not a.source_tag or a.source_tag in db['sources'][c['source_id']]['tags'])][:max(1,min(a.limit,100))]
        elif a.cmd=='detail':r=db['clips'].get(a.clip)
        else:
            r=check_plan(db,read(a.job),max(1,min(a.limit,10)),a.threshold)
            if a.out:
                save(a.out,r);r={k:v for k,v in r.items() if k!='matches'}
    else:
        with transaction(a.db) as db:
            if a.cmd=='register-plan':r=register_plan(db,read(a.job))
            elif a.cmd=='register-source':r=register_source(db,a.transcript,a.source_tag,a.review_report)
            elif a.cmd=='ingest-qa':r=ingest_qa(db,a.folder,a.run_id,a.artifact_id)
            elif a.cmd=='review':editorial_review(db,a.clip,a.revision,a.decision,a.reviewer,a.note,a.confirmed_review);r={'recorded':a.decision}
            elif a.cmd=='duplicate-record':r=record_duplicate(db,a.clip,a.target,a.reviewer,a.reason,a.confirmed_same_idea)
            elif a.cmd=='archive-record':record_archive(db,a.clip,a.revision,a.file,a.locator,a.confirmed_private);r={'recorded':'archive_reference_only'}
            else:record_publication(db,a.clip,a.revision,a.platform,a.post_id,a.published_at);r={'recorded':'publication_reference_only'}
    print(json.dumps(r,ensure_ascii=False,separators=(',',':')))
if __name__=='__main__':main()
