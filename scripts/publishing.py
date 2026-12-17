#!/usr/bin/env python3
"""V2.4: evidence-bound editorial scores, private draft calendar, and publishing packages."""
from __future__ import annotations
import argparse
import csv
import datetime as dt
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo
from catalog import (DEFAULT as CATALOG_DEFAULT,load,save,transaction,read,sha,now,normalize,bounded,
                     get_revision,state,publication_history)
from source_identity import valid_sha,sha256_file
from brand_profile import configured,active

DEFAULT=Path(__file__).resolve().parent.parent/'config/publishing.json'
DRAFT_STATUS='draft_requires_approval'
def policy(path=DEFAULT):
    p=read(path)
    if configured():
        b=configured()
        if p.get("brand")!=b["name"] or p.get("website")!=b["website"]:raise ValueError("Publishing policy belongs to another brand")
    if p.get('version')!=1 or sum(p['rubric'].values())!=100 or any(type(x) is not int or x<=0 for x in p['rubric'].values()):raise ValueError('Invalid rubric configuration')
    ZoneInfo(p['timezone'])
    if not 0<=p['minimum_score']<=100 or not 0<=p['topic_cooldown_days']<=14:raise ValueError('Invalid publishing policy')
    topics=[x['id'] for x in p['topics']]
    if 'agent' not in topics or len(topics)!=len(set(topics)):raise ValueError('Invalid topic IDs')
    for name,profile in p['platforms'].items():
        slot=dt.time.fromisoformat(profile['slot'])
        if slot.tzinfo is not None:raise ValueError('Slot must be local time')
        if not 180<=profile['caption_chars']<=2000 or not 20<=profile['title_chars']<=200 or not 2<=profile['hashtags']<=8:raise ValueError('Invalid copy profile')
    return p

def topic_guess(title,idea,p):
    text=' '+normalize(title+' '+idea)+' '
    choices=[(sum((' '+normalize(word)+' ') in text for word in t['keywords']),i,t['id']) for i,t in enumerate(p['topics'])]
    return max(choices,key=lambda x:(x[0],-x[1]))[2] if max(x[0] for x in choices)>0 else 'agent'

def topic_info(topic,p):
    return next((x for x in p['topics'] if x['id']==topic),None)

def proof_key(rev):
    proof=rev.get('proof',{})
    if not valid_sha(proof.get('video_sha256')) or not valid_sha(proof.get('post_sha256')):raise ValueError('Technical proof missing')
    return sha({k:proof.get(k) for k in ('video_sha256','post_sha256','srt_sha256','raw_srt_sha256')})

def score_value(ratings,p):
    if set(ratings)!=set(p['rubric']) or any(type(v) is not int or not 0<=v<=5 for v in ratings.values()):raise ValueError('Every rubric dimension must be an integer 0–5')
    return round(sum(p['rubric'][k]*ratings[k]/5 for k in p['rubric']),2)

def assess(db,uid,rid,ratings,reviewer,reason,cover_time,topic,p,confirmed=False):
    row=db['clips'].get(uid);rev=get_revision(db,uid,rid)
    if not confirmed or rev.get('technical')!='passed' or rev.get('editorial')!='approved':raise ValueError('Assess only a technically passed, editorially approved, actually reviewed video')
    if not bounded(reviewer,80) or not bounded(reason,350):raise ValueError('Reviewer and evidence-based reason required')
    seconds=row['end']-row['start']
    if type(cover_time) not in (int,float) or not 0<=cover_time<seconds:raise ValueError('Cover frame must be inside source body, not CTA')
    auto=topic=='auto'
    if auto:topic=topic_guess(rev['title'],rev['idea'],p)
    if topic_info(topic,p) is None:raise ValueError('Unknown topic')
    value=score_value(ratings,p)
    obj=dict(version=p['version'],policy_sha256=sha(p),proof_key=proof_key(rev),ratings=ratings,score=value,
             topic=topic,topic_origin='keyword_hint' if auto else 'editor_confirmed',cover_seconds=round(cover_time,3),
             reviewer=bounded(reviewer,80),reason=bounded(reason,350),assessed_at=now(),kind='editorial_rubric_not_viral_prediction')
    rev['assessment']=obj
    return obj

def active_assessment(rev,p):
    a=rev.get('assessment')
    if not a or a.get('policy_sha256')!=sha(p):return None
    try:
        if a.get('proof_key')!=proof_key(rev):return None
    except ValueError:return None
    if a.get('score')!=score_value(a['ratings'],p) or not topic_info(a.get('topic'),p):return None
    return a

def published_platforms(clip):
    return {q['platform'] for r in clip['revisions'].values() for q in publication_history(r)}

def candidate_rows(db,p,platforms,ignore_draft=None):
    if configured() and not configured()["enabled"]:return [],{}
    blocked={};rows=[]
    def miss(reason):blocked[reason]=blocked.get(reason,0)+1
    reserved={(x['clip_id'],x['platform']) for d in db.get('publishing_drafts',{}).values()
              if d.get('status')=='proposed' and d.get('draft_id')!=ignore_draft for x in d.get('entries',[])}
    for clip in db['clips'].values():
        uid=clip['clip_id']
        if clip.get('duplicate_of'):miss('confirmed_duplicate');continue
        rs=list(clip['revisions'].values())
        passed=[r for r in rs if r.get('technical')=='passed']
        if not passed:miss('no_verified_output');continue
        approved=[r for r in passed if r.get('editorial')=='approved']
        if not approved:miss('needs_editorial_approval');continue
        archived=[r for r in approved if r.get('proof',{}).get('video_sha256') and r.get('storage')=='archive_recorded' and
                  r.get('archive',{}).get('video_sha256')==r['proof']['video_sha256']]
        if not archived:miss('no_verified_private_archive_record');continue
        ranked=[]
        for rev in archived:
            a=active_assessment(rev,p)
            if a and a['score']>=p['minimum_score'] and all(a['ratings'][k]>=v for k,v in p['minimum_ratings'].items()):
                ranked.append((a['score'],rev.get('technical_checked_at',''),rev,a))
        if not ranked:miss('missing_or_below_editorial_score');continue
        _,_,rev,a=max(ranked,key=lambda x:(x[0],x[1],x[2]['revision_id']))
        used=published_platforms(clip)
        eligible=[x for x in platforms if x not in used and (uid,x) not in reserved]
        if not eligible:miss('published_or_reserved_on_all_platforms');continue
        rows.append(dict(clip_id=uid,revision_id=rev['revision_id'],title=rev['title'],idea=rev['idea'],topic=a['topic'],
                          score=a['score'],archive_locator=rev['archive']['locator'],proof_key=proof_key(rev),
                          video_sha256=rev['proof']['video_sha256'],cover_seconds=a['cover_seconds'],platforms=eligible))
    rows.sort(key=lambda r:(-r['score'],r['clip_id']))
    return rows,blocked

def backlog(db,p):
    topics={};states={}
    for c in db['clips'].values():
        k=topic_guess(c['title'],c['idea'],p);topics[k]=topics.get(k,0)+1
        st=state(c);states[st]=states.get(st,0)+1
    rows,blocked=candidate_rows(db,p,list(p['platforms']))
    return dict(total=len(db['clips']),state_counts=states,topic_counts=topics,eligible=len(rows),blocked=blocked,
                note='Topic counts are metadata hints; editorial scores require actual approved footage.')

def validate_platforms(platforms,p):
    if not platforms or len(platforms)!=len(set(platforms)) or any(x not in p['platforms'] for x in platforms):raise ValueError('Unknown/duplicate platform')
    return list(platforms)

def make_plan(db,start,days,p,platforms=None):
    if configured():active()
    platforms=validate_platforms(platforms or list(p['platforms']),p)
    first=dt.date.fromisoformat(start);tz=ZoneInfo(p['timezone'])
    if first<dt.datetime.now(tz).date():raise ValueError('Start date must be today or future in configured timezone')
    if type(days) is not int or not 1<=days<=90:raise ValueError('Plan horizon 1–90 days')
    rows,blocked=candidate_rows(db,p,platforms)
    active=[x for d in db.get('publishing_drafts',{}).values() if d.get('status')=='proposed' for x in d.get('entries',[])]
    occupied={(x['platform'],x['scheduled_local']) for x in active}
    reserved_dates={dt.date.fromisoformat(x['scheduled_local'][:10]) for x in active}
    # Topic history includes proposed posts; use a set per date instead of counting crossposts as different shorts.
    topic_dates={}
    for x in active:topic_dates.setdefault(x['topic'],set()).add(dt.date.fromisoformat(x['scheduled_local'][:10]))
    for c in db['clips'].values():
        for rev in c['revisions'].values():
            a=rev.get('assessment') or {}
            topic=a.get('topic') or topic_guess(c['title'],c['idea'],p)
            for item in publication_history(rev):
                when=dt.datetime.fromisoformat(item['published_at'].replace('Z','+00:00')).astimezone(tz).date()
                topic_dates.setdefault(topic,set()).add(when)
    entries=[];used=set();current=dt.datetime.now(tz)
    for k in range(days):
        day=first+dt.timedelta(days=k)
        if day in reserved_dates:continue
        available=[]
        for r in rows:
            if r['clip_id'] in used:continue
            eligible=[]
            for platform in r['platforms']:
                stamp=dt.datetime.combine(day,dt.time.fromisoformat(p['platforms'][platform]['slot']),tz)
                if stamp>current and (platform,stamp.isoformat()) not in occupied:
                    eligible.append((platform,stamp.isoformat()))
            if eligible:available.append((r,eligible))
        if not available:continue
        # Prefer a distinct topic when possible, but do not fabricate a clip to fill a gap.
        def repeated(r):return any(abs((day-other).days)<=p['topic_cooldown_days'] for other in topic_dates.get(r['topic'],set()))
        rank=lambda e:(repeated(e[0]),-e[0]['score'],-len(e[1]),e[0]['clip_id'])
        row,slots=min(available,key=rank);used.add(row['clip_id']);topic_dates.setdefault(row['topic'],set()).add(day)
        for platform,stamp in slots:
            e={k:v for k,v in row.items() if k not in ('platforms','idea')};e.update(platform=platform,scheduled_local=stamp)
            entries.append(e);occupied.add((platform,stamp))
    result=dict(version=1,status=DRAFT_STATUS,timezone=p['timezone'],policy_sha256=sha(p),start_date=start,days=days,
        platforms=platforms,unique_clips=len(used),planned_posts=len(entries),eligible_clips=len(rows),blocked=blocked,entries=entries,
        note='Proposed times only, not platform-scheduled; verify archive availability, cover/copy and approve before any posting.')
    result['draft_id']='draft-'+sha(result)[:24]
    return result

def record_draft(db,draft,p):
    if configured():active()
    if draft.get('status')!=DRAFT_STATUS or draft.get('policy_sha256')!=sha(p) or not draft.get('entries'):raise ValueError('Only nonempty current-policy proposed plans can be recorded')
    supplied=draft.get('draft_id');raw={k:v for k,v in draft.items() if k!='draft_id'}
    if supplied!='draft-'+sha(raw)[:24]:raise ValueError('Draft fingerprint mismatch')
    drafts=db.setdefault('publishing_drafts',{})
    old=drafts.get(supplied)
    if old:
        if old.get('status')=='proposed':return {'draft_id':supplied,'status':'already_proposed'}
        raise ValueError('Cancelled draft must be regenerated')
    platforms=validate_platforms(draft['platforms'],p);first=dt.date.fromisoformat(draft['start_date']);days=draft['days']
    if type(days) is not int or not 1<=days<=90 or draft.get('timezone')!=p['timezone']:raise ValueError('Invalid draft horizon/timezone')
    rows,_=candidate_rows(db,p,platforms);eligible={r['clip_id']:r for r in rows}
    occupied={(x['platform'],x['scheduled_local']) for d in drafts.values() if d.get('status')=='proposed' for x in d['entries']}
    reserved_dates={dt.date.fromisoformat(x['scheduled_local'][:10]) for d in drafts.values() if d.get('status')=='proposed' for x in d['entries']}
    seen=set();slots=set();daily={};clip_days={}
    for e in draft['entries']:
        row=eligible.get(e['clip_id']);key=(e['clip_id'],e['platform']);slot=(e['platform'],e['scheduled_local'])
        if not row or e['platform'] not in row['platforms'] or any(e[k]!=row[k] for k in ('revision_id','proof_key','video_sha256','archive_locator','topic','score','cover_seconds','title')):
            raise ValueError('Draft no longer matches an eligible approved revision')
        stamp=dt.datetime.fromisoformat(e['scheduled_local'])
        tz=ZoneInfo(p['timezone']);day=stamp.date()
        expected=dt.datetime.combine(day,dt.time.fromisoformat(p['platforms'][e['platform']]['slot']),tz)
        if stamp.tzinfo is None or stamp.isoformat()!=expected.isoformat() or stamp<=dt.datetime.now(tz) or not first<=day<first+dt.timedelta(days=days):
            raise ValueError('Draft slot invalid or no longer in future')
        if day in reserved_dates or (day in daily and daily[day]!=e['clip_id']) or (e['clip_id'] in clip_days and clip_days[e['clip_id']]!=day):
            raise ValueError('One distinct clip per date; no repeated clip across dates')
        daily[day]=e['clip_id'];clip_days[e['clip_id']]=day
        if key in seen or slot in slots or slot in occupied:raise ValueError('Duplicate post/slot reservation')
        seen.add(key);slots.add(slot)
    if draft.get('planned_posts')!=len(seen) or draft.get('unique_clips')!=len(clip_days):raise ValueError('Draft count mismatch')
    drafts[supplied]=dict(draft,status='proposed',recorded_at=now())
    return {'draft_id':supplied,'status':'proposed','posts':len(draft['entries'])}

def audit_draft(db,draft_id,p):
    draft=db.get('publishing_drafts',{}).get(draft_id)
    if not draft:raise ValueError('Unknown proposed draft')
    rows,_=candidate_rows(db,p,draft['platforms'],ignore_draft=draft_id);eligible={r['clip_id']:r for r in rows}
    valid=[];stale=[];current=dt.datetime.now(ZoneInfo(p['timezone']))
    for e in draft['entries']:
        r=eligible.get(e['clip_id']);reason=None
        if draft.get('status')!='proposed':reason='proposal_not_active'
        elif draft.get('policy_sha256')!=sha(p):reason='policy_changed'
        elif dt.datetime.fromisoformat(e['scheduled_local'])<=current:reason='slot_passed'
        elif not r or e['platform'] not in r['platforms']:reason='no_longer_eligible_or_published'
        elif any(e[k]!=r[k] for k in ('revision_id','proof_key','video_sha256','archive_locator','topic','score','cover_seconds','title')):reason='reviewed_revision_or_score_changed'
        item={k:e[k] for k in ('clip_id','platform','scheduled_local')}
        if reason:stale.append(dict(item,reason=reason))
        else:valid.append(item)
    return dict(draft_id=draft_id,status=draft['status'],valid=len(valid),stale=stale,note='Check actual archive copy, cover and caption; no platform scheduling performed.')

def cancel_draft(db,draft_id):
    d=db.get('publishing_drafts',{}).get(draft_id)
    if not d or d.get('status')!='proposed':raise ValueError('No active proposal with this ID')
    d['status']='cancelled';d['cancelled_at']=now();return {'draft_id':draft_id,'status':'cancelled'}

def truncate(text,n):
    text=' '.join(text.split())
    if len(text)<=n:return text
    head=text[:max(1,n-1)]
    if ' ' in head:head=head.rsplit(' ',1)[0]
    return head.rstrip(' ,.;:')+'…'

def platform_copy(rev,a,p):
    if configured():active()
    topic=topic_info(a['topic'],p)
    out={}
    for name,profile in p['platforms'].items():
        title=truncate(rev['title'],profile['title_chars'])
        tags=list(dict.fromkeys(p['base_hashtags']+topic['hashtags']))[:profile['hashtags']]
        suffix='\n\n'+p['cta']+'\n'+' '.join(tags)
        available=profile['caption_chars']-len(suffix)-len(title)-2
        idea=rev['idea'] if normalize(rev['idea'])!=normalize(rev['title']) else ''
        body=title+('\n\n'+truncate(idea,available) if idea and available>=25 else '')
        if len(body+suffix)>profile['caption_chars']:body=truncate(title,profile['caption_chars']-len(suffix))
        out[name]=dict(title=title,caption=body+suffix,hashtags=tags,status='draft_review_required')
    return out

def package(db,uid,rid,video,post_file,out,p):
    if configured():active()
    rev=get_revision(db,uid,rid);clip=db['clips'][uid]
    if clip.get('duplicate_of') or rev.get('technical')!='passed' or rev.get('editorial')!='approved':raise ValueError('Package only nonduplicate approved, verified output')
    a=active_assessment(rev,p)
    if not a:raise ValueError('Current editorial assessment required')
    video=Path(video);post_file=Path(post_file)
    if sha256_file(post_file)!=rev['proof']['post_sha256']:raise ValueError('Post metadata differs from reviewed proof')
    post=read(post_file)
    if post.get('style')!='pro' or post.get('layout') not in ('full','screen') or post.get('outro_seconds')!=3:raise ValueError('Thumbnail panel requires reviewed Pro full/screen layout')
    if abs(float(post.get('source_duration',0))-(clip['end']-clip['start']))>.11:raise ValueError('Post body duration differs from registered span')
    if sha256_file(video)!=rev['proof']['video_sha256']:raise ValueError('Video file differs from reviewed proof')
    if rev['proof'].get('width')!=1080 or rev['proof'].get('height')!=1920:raise ValueError('Package expects vertical HQ video')
    if not 0<=a['cover_seconds']<clip['end']-clip['start']:raise ValueError('Cover frame outside content body')
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    from thumbnail import create_thumbnails
    files=create_thumbnails(video,out,rev['title'],p['brand'],p['website'],a['cover_seconds'])
    copy_data=platform_copy(rev,a,p)
    save(out/'platform-copy.json',copy_data)
    result=dict(clip_id=uid,revision_id=rid,video_sha256=rev['proof']['video_sha256'],video_basename=video.name,
                proof_key=proof_key(rev),score=a['score'],topic=a['topic'],cover_seconds=a['cover_seconds'],
                post_sha256=rev['proof']['post_sha256'],status='draft_review_required',files=[dict(file=f.name,sha256=sha256_file(f)) for f in files+[out/'platform-copy.json']],
                note='No upload/post. Check selected image, crop, privacy and copy before use.')
    save(out/'publish-packet.json',result)
    return result

def write_csv(path,draft):
    fields=['scheduled_local','platform','title','topic','score','clip_id','revision_id','archive_locator','video_sha256']
    with Path(path).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader()
        for e in draft['entries']:
            # Guard against spreadsheet formula execution for editorial text.
            row={k:("'"+v if isinstance(v,str) and v[:1] in ('=','+','-','@') else v) for k,v in e.items()};w.writerow(row)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',default=str(CATALOG_DEFAULT));p.add_argument('--policy',default=str(DEFAULT))
    sub=p.add_subparsers(dest='cmd',required=True)
    sub.add_parser('backlog')
    a=sub.add_parser('rank');a.add_argument('--limit',type=int,default=10)
    a=sub.add_parser('assess');a.add_argument('clip');a.add_argument('revision');a.add_argument('--ratings',required=True);a.add_argument('--reviewer',required=True);a.add_argument('--reason',required=True);a.add_argument('--cover-seconds',type=float,required=True);a.add_argument('--topic',default='auto');a.add_argument('--confirmed-reviewed',action='store_true')
    a=sub.add_parser('plan');a.add_argument('--start',required=True);a.add_argument('--days',type=int,default=14);a.add_argument('--platforms',nargs='+');a.add_argument('--out',required=True);a.add_argument('--csv')
    a=sub.add_parser('record-draft');a.add_argument('draft')
    a=sub.add_parser('cancel-draft');a.add_argument('draft_id')
    a=sub.add_parser('audit-draft');a.add_argument('draft_id')
    a=sub.add_parser('package');a.add_argument('clip');a.add_argument('revision');a.add_argument('video');a.add_argument('post');a.add_argument('out')
    a=p.parse_args();cfg=policy(a.policy)
    if a.cmd in ('backlog','rank','plan','package','audit-draft'):
        db=load(a.db)
        if a.cmd=='backlog':r=backlog(db,cfg)
        elif a.cmd=='audit-draft':r=audit_draft(db,a.draft_id,cfg)
        elif a.cmd=='rank':
            rows,blocked=candidate_rows(db,cfg,list(cfg['platforms']));r={'eligible':len(rows),'blocked':blocked,'top':rows[:max(1,min(a.limit,30))]}
        elif a.cmd=='plan':
            draft=make_plan(db,a.start,a.days,cfg,a.platforms);save(a.out,draft)
            if a.csv:write_csv(a.csv,draft)
            r={k:v for k,v in draft.items() if k!='entries'}
        else:r=package(db,a.clip,a.revision,a.video,a.post,a.out,cfg)
    else:
        with transaction(a.db) as db:
            if a.cmd=='assess':r=assess(db,a.clip,a.revision,read(a.ratings),a.reviewer,a.reason,a.cover_seconds,a.topic,cfg,a.confirmed_reviewed)
            elif a.cmd=='record-draft':r=record_draft(db,read(a.draft),cfg)
            else:r=cancel_draft(db,a.draft_id)
    print(json.dumps(r,ensure_ascii=False,separators=(',',':')))
if __name__=='__main__':main()
