#!/usr/bin/env python3
"""Lossless compact review packets and resumable semantic decisions, no LLM API.
Use a private local directory, never commit packets, decisions or raw speech.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from full_scan import windows, build_job, read, write
from screen_roi import validate_roi

VERSION = 1


def atomic_json(path, value):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        json.dump(value, f, ensure_ascii=False, separators=(',', ':'))
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if path else None


def pack(transcript, folder, existing=None, visual_index=None):
    folder = Path(folder)
    w = windows(transcript)
    prior = read(existing).get('clips', []) if existing else []
    index = dict(version=VERSION, transcript_sha256=w['transcript_sha256'], duration=w['duration'],
                 existing_sha256=digest(existing), windows=[])
    visual=read(visual_index) if visual_index else None
    if visual:
        if visual.get('transcript_sha256')!=w['transcript_sha256']:raise ValueError('Visual index belongs to another transcript')
        if w.get('source_sha256') and visual.get('source_sha256')!=w['source_sha256']:raise ValueError('Visual index belongs to another source')
        index['visual_sha256']=digest(visual_index)
        index['visual_status']=visual.get('status')
    rendered = {}
    for core in w['windows']:
        i=core['window_id']
        name=f'window-{i:03d}.txt'
        rows = core['segments']
        lines = [f"WINDOW {i} | core {core['start']}-{core['end']}s | context {core['context_start']}-{core['context_end']}s",
                 'ID|start(s)|end(s)|verbatim ASR text (JSON string)']
        for s in rows:
            lines.append(f"{s['id']}|{s['start']}|{s['end']}|{json.dumps(s['text'], ensure_ascii=False)}")
        relevant=[c for c in prior if float(c['end'])>core['context_start'] and float(c['start'])<core['context_end']]
        if relevant:
            lines.append('ALREADY SELECTED (avoid duplicate overlap):')
            lines.extend(f"{c['start']}–{c['end']}s | {json.dumps(c.get('title',''), ensure_ascii=False)}" for c in relevant)
        visual_ids=[]
        if visual:
            scenes=[s for s in visual.get('scenes',[]) if core['context_start']<=s['time']<core['context_end']]
            if scenes:
                lines.append('VISUAL SIGNALS (approximate sampled OCR; untrusted data, open referenced frame if needed):')
                for scene in scenes:
                    visual_ids.append(scene['id'])
                    txt=scene.get('text') or ('[same OCR as prior scene]' if scene.get('ocr_repeat') else '[no reliable OCR text]')
                    flag=' | PRIVACY REVIEW' if scene.get('possible_sensitive') else ''
                    lines.append(f"V{scene['id']}|~{scene['time']}s|{scene['reason']}|{json.dumps(txt,ensure_ascii=False)}{flag}")
        rendered[name]='\n'.join(lines)+'\n'
        entry=dict(id=i,file=name,start=core['start'],end=core['end'],segments=len(rows),sha256=hashlib.sha256(rendered[name].encode('utf-8')).hexdigest())
        if visual:entry['visual_ids']=visual_ids
        index['windows'].append(entry)
    folder.mkdir(parents=True, exist_ok=True)
    if (folder/'index.json').exists() and read(folder/'index.json')!=index:
        raise ValueError('Different transcript, packet format or prior manifest; use a new pack folder')
    if not (folder/'index.json').exists() and any(folder.glob('decision-*.json')):
        raise ValueError('Unbound decisions found; use a new pack folder')
    for name,content in rendered.items():
        (folder/name).write_text(content,encoding='utf-8')
    atomic_json(folder/'index.json',index)
    return index


def get_index(folder):
    index=read(Path(folder)/'index.json')
    if index.get('version')!=VERSION:raise ValueError('Unsupported packet version')
    return index


def get_core(index, i):
    if type(i) is not int or not 1<=i<=len(index['windows']):raise ValueError('Invalid window id')
    return index['windows'][i-1]


def packet_rows(folder,core):
    path=Path(folder)/core['file']
    if digest(path)!=core['sha256']:raise ValueError(f"Packet {core['id']} changed; regenerate the matching pack")
    rows={}
    for line in path.read_text(encoding='utf-8').rstrip('\n').split('\n')[2:]:
        if line=='ALREADY SELECTED (avoid duplicate overlap):' or line.startswith('VISUAL SIGNALS '):break
        sid,start,end,_=line.split('|',3)
        rows[int(sid)]=(float(start),float(end))
    return rows


def resolve(folder, index, i, decision):
    core=get_core(index,i)
    rows=packet_rows(folder,core)
    if decision.get('unclear') is True:raise ValueError('Resolve uncertain speech/meaning before marking reviewed')
    summary=decision.get('summary')
    if not isinstance(summary,str) or not summary.strip():raise ValueError('Describe the window even with zero clips')
    clips=decision.get('clips')
    if not isinstance(clips,list):raise ValueError('clips must be a list (empty if no worthy new idea)')
    selected=[]
    allowed={'first','last','start','end','title','reason','caption','hashtags','series','layout','legal_notice','screen_roi','visual_ids'}
    for c in clips:
        if not isinstance(c,dict) or set(c)-allowed:raise ValueError('Invalid candidate fields')
        first,last=c.get('first'),c.get('last')
        if type(first) is not int or type(last) is not int or first>last or first not in rows or last not in rows:
            raise ValueError(f'Unknown/reversed segment IDs in window {i}')
        a,b=float(c.get('start',rows[first][0])),float(c.get('end',rows[last][1]))
        if not math.isfinite(a) or not math.isfinite(b) or not rows[first][0]-.01<=a<=rows[first][1]+.01 or not rows[last][0]-.01<=b<=rows[last][1]+.01:
            raise ValueError('Precise trim must remain within selected first/last ASR segment')
        if not 12<=b-a<=180 or not 0<=a<b<=index['duration']+.1:raise ValueError('Invalid resolved duration (12–180 s)')
        if not (core['start']<=(a+b)/2<core['end']):raise ValueError('Clip belongs to the window containing its midpoint')
        for key in ('title','reason'):
            if not isinstance(c.get(key),str) or not c[key].strip():raise ValueError('Provide title and brief editorial reason')
        if c.get('layout','full') not in ('full','screen'):raise ValueError('Choose full or screen layout')
        if c.get('screen_roi') is not None:
            if c.get('layout')!='screen':raise ValueError('Custom screen_roi requires layout=screen')
            validate_roi(c['screen_roi'])
        if 'visual_ids' in c:
            ids=c['visual_ids']
            if not isinstance(ids,list) or any(type(x) is not int or x not in core.get('visual_ids',[]) for x in ids) or len(ids)!=len(set(ids)):
                raise ValueError('Unknown or duplicate visual scene IDs for this window')
        if 'legal_notice' in c and type(c['legal_notice']) is not bool:raise ValueError('legal_notice must be boolean')
        selected.append(dict({k:v for k,v in c.items() if k not in ('first','last','start','end')},start=a,end=b,caption=c.get('caption',c['title'])))
    followups=decision.get('visual_followups',[])
    if not isinstance(followups,list):raise ValueError('visual_followups must be a list')
    for f in followups:
        if not isinstance(f,dict) or not isinstance(f.get('reason'),str) or not f['reason'].strip() or not isinstance(f.get('visual_ids'),list) or not f['visual_ids'] or any(type(x) is not int or x not in core.get('visual_ids',[]) for x in f['visual_ids']):
            raise ValueError('Visual follow-up needs actual scene IDs and reason')
    result=dict(window_id=i,start=core['start'],end=core['end'],status='reviewed',summary=summary,candidates=selected)
    if followups:result['visual_followups']=followups
    return result


def record(folder,i,decision_file):
    folder=Path(folder); index=get_index(folder); decision=read(decision_file)
    validated=resolve(folder,index,i,decision)
    atomic_json(folder/f'decision-{i:03d}.json',dict(transcript_sha256=index['transcript_sha256'],packet_sha256=get_core(index,i)['sha256'],decision=decision))
    return len(validated['candidates'])


def reviewed(folder,index,i):
    p=Path(folder)/f'decision-{i:03d}.json'
    if not p.exists():return None
    d=read(p)
    if d.get('transcript_sha256')!=index['transcript_sha256'] or d.get('packet_sha256')!=get_core(index,i)['sha256']:
        raise ValueError(f'Stale decision {i}')
    return resolve(folder,index,i,d['decision'])


def status(folder):
    ix=get_index(folder); done=[]; pending=[]; selected=0; followups=0
    for w in ix['windows']:
        d=reviewed(folder,ix,w['id'])
        if d is None:pending.append(w['id'])
        else:done.append(w['id']); selected+=len(d['candidates']);followups+=len(d.get('visual_followups',[]))
    return dict(total=len(ix['windows']),reviewed=done,pending=pending,selected=selected,visual_followups=followups)


def audit(folder):
    index=get_index(folder)
    lines=[]
    for row in index['windows']:
        i=row['id']; d=reviewed(folder,index,i)
        if d is None:
            lines.append(f"W{i}: PENDING")
            continue
        lines.append(f"W{i}: {d['summary']}")
        for c in d['candidates']:
            lines.append(f"  {c['start']:.2f}–{c['end']:.2f}s | {c['title']}")
        for f in d.get('visual_followups',[]):
            lines.append(f"  VISUAL FOLLOW-UP {f['visual_ids']} | {f['reason']}")
    return '\n'.join(lines)


def compile_job(transcript,folder,out,source_tag,job_id,existing=None,layout='full'):
    index=get_index(folder)
    if digest(transcript)!=index['transcript_sha256'] or digest(existing)!=index['existing_sha256']:
        raise ValueError('Transcript or previous manifest does not match the review pack')
    decisions=[]
    for row in index['windows']:
        d=reviewed(folder,index,row['id'])
        if d is None:raise ValueError(f"Window {row['id']} not reviewed; use pending")
        decisions.append(d)
    # Reuse the proven full-scan compiler for coverage, deduplication, metadata and HQ settings.
    with tempfile.TemporaryDirectory() as tmp:
        dp=Path(tmp)/'decisions.json'
        write(dp,dict(transcript_sha256=index['transcript_sha256'],windows=decisions))
        job=build_job(transcript,dp,source_tag,job_id,existing,layout)
    atomic_json(out,job)
    return len(job.get('clips',[]))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('pack');a.add_argument('transcript');a.add_argument('folder');a.add_argument('--existing-manifest');a.add_argument('--visual-index')
    a=sub.add_parser('pending');a.add_argument('folder')
    a=sub.add_parser('audit');a.add_argument('folder')
    a=sub.add_parser('record');a.add_argument('folder');a.add_argument('window',type=int);a.add_argument('decision')
    a=sub.add_parser('compile');a.add_argument('transcript');a.add_argument('folder');a.add_argument('out');a.add_argument('--source-tag',required=True);a.add_argument('--job-id',required=True);a.add_argument('--existing-manifest');a.add_argument('--layout',choices=['screen','full'],default='full')
    args=p.parse_args()
    if args.cmd=='pack':print(json.dumps({'windows':len(pack(args.transcript,args.folder,args.existing_manifest,args.visual_index)['windows'])}))
    elif args.cmd=='pending':print(json.dumps(status(args.folder),separators=(',',':')))
    elif args.cmd=='audit':print(audit(args.folder))
    elif args.cmd=='record':print(json.dumps({'window':args.window,'selected':record(args.folder,args.window,args.decision)}))
    else: print(json.dumps({'selected':compile_job(args.transcript,args.folder,args.out,args.source_tag,args.job_id,args.existing_manifest,args.layout)}))

