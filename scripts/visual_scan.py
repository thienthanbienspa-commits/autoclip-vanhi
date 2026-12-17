#!/usr/bin/env python3
"""Local sparse screen/scene index: sample full timeline, OCR selected changes only."""
from __future__ import annotations
import argparse
import hashlib
import io
import json
import math
import os
import re
import subprocess
from pathlib import Path
from difflib import SequenceMatcher
from PIL import Image, ImageChops, ImageStat
from source_identity import verify_source

SENSITIVE_CONTEXT=re.compile(r'(?i)\b(?:password|passwd|secret|api[ _-]?key|access[ _-]?token|refresh[ _-]?token|authorization|private[ _-]?key|verification code|otp|mật khẩu|mã xác thực|khóa api)\b')
REDACT_PATTERNS=[
    (re.compile(r'(?i)\b(?:github_pat_|gh[pousr]_|sk-[a-z0-9_-]{8,}|AIza)[A-Za-z0-9_-]{8,}'), '[REDACTED_TOKEN]'),
    (re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b'), '[REDACTED_EMAIL]'),
    (re.compile(r'(?<!\d)(?:\+84|0)[0-9][0-9 .-]{7,12}[0-9](?!\d)'), '[REDACTED_PHONE_LIKE_VALUE]'),
    (re.compile(r'\b[A-Za-z0-9_+/=-]{28,}\b'), '[REDACTED_LONG_VALUE]'),
]
def sanitize_ocr(text,limit=450):
    flagged=bool(SENSITIVE_CONTEXT.search(text))
    lines=[]
    for line in text.splitlines():
        if SENSITIVE_CONTEXT.search(line):
            lines.append('[CREDENTIAL-RELATED TEXT: REVIEW FRAME PRIVATELY]');flagged=True;continue
        for pattern,replacement in REDACT_PATTERNS:
            line,n=pattern.subn(replacement,line)
            if n:flagged=True
        line=re.sub(r'\s+',' ',line).strip()
        if line:lines.append(line)
    clean=' · '.join(dict.fromkeys(lines))
    return clean[:limit],flagged

def signature(im):
    return im.convert('L').resize((64,36),Image.Resampling.BILINEAR)

def difference(a,b):
    diff=ImageChops.difference(a,b)
    avg=ImageStat.Stat(diff).mean[0]
    # Local tile catches changes in a subsection of a mostly static slide.
    tile=max(ImageStat.Stat(diff.crop((x,y,x+16,y+12))).mean[0] for x in range(0,64,16) for y in range(0,36,12))
    return round(avg,2), round(tile,2)

def ocr(im,language):
    buf=io.BytesIO();im.save(buf,format='PNG')
    try:
        r=subprocess.run(['tesseract','stdin','stdout','-l',language,'--psm','11'],input=buf.getvalue(),capture_output=True,timeout=25,env=dict(os.environ,OMP_THREAD_LIMIT="1"))
        if r.returncode:return '',False,'error'
        text,flag=sanitize_ocr(r.stdout.decode('utf-8',errors='replace'))
        return text,flag,'ok'
    except (OSError,subprocess.TimeoutExpired):return '',False,'error'

def scan(source,transcript,out,interval=5,heartbeat=45,min_gap=10,lang='vie+eng'):
    source=Path(source);transcript=Path(transcript);out=Path(out)
    if not (math.isfinite(interval) and 1<=interval<=30 and interval<=min_gap<=heartbeat<=300):raise ValueError('Invalid sampling intervals')
    if not re.fullmatch(r'[a-z]{3}(?:\+[a-z]{3})*',lang):raise ValueError('Invalid OCR languages')
    langs=subprocess.check_output(['tesseract','--list-langs'],text=True).splitlines()
    if not set(lang.split('+')).issubset(set(x.strip() for x in langs)):raise ValueError('Missing requested Tesseract language pack')
    raw=transcript.read_bytes();t=json.loads(raw)
    sha=verify_source(source,t.get('source_sha256'))
    probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(source)]))
    stream=next(x for x in probe['streams'] if x['codec_type']=='video');duration=float(probe['format']['duration'])
    if not math.isfinite(duration) or duration<=0:raise ValueError('Invalid source duration')
    if abs(float(t['duration'])-duration)>.5:raise ValueError('Transcript duration does not match visual source')
    sw,sh=int(stream['width']),int(stream['height'])
    scale=min(1,1280/max(sw,sh));w=max(2,int(sw*scale)//2*2);h=max(2,int(sh*scale)//2*2)
    out.mkdir(parents=True,exist_ok=True);frames=out/'frames';frames.mkdir(exist_ok=True)
    cmd=['ffmpeg','-v','error','-threads','2','-i',str(source),'-an','-sn','-dn',
         '-vf',f'fps=1/{interval}:start_time=0:round=near,scale={w}:{h}:flags=bilinear','-pix_fmt','rgb24','-f','rawvideo','pipe:1']
    entries=[];last_sig=None;last_t=-float('inf');last_text='';last_image=None;last_sample=None;samples=0
    proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    def keep(im,ts,reason,sig,avg,tile):
        nonlocal last_sig,last_t,last_text
        text,flag,status=ocr(im,lang)
        same=bool(text and last_text and SequenceMatcher(None,text,last_text,autojunk=False).ratio()>=.93)
        if text:last_text=text
        sid=len(entries)+1;name=f'frames/scene-{sid:04d}.jpg'
        im.save(out/name,quality=85,optimize=True)
        entries.append(dict(id=sid,time=round(ts,2),reason=reason,mean_change=avg,tile_change=tile,
                            text='' if same else text,ocr_status=status,ocr_repeat=same,possible_sensitive=flag,frame=name))
        last_sig=sig;last_t=ts
    try:
        size=w*h*3
        while True:
            block=proc.stdout.read(size)
            if not block:break
            if len(block)!=size:raise RuntimeError('Incomplete sampled frame')
            im=Image.frombytes('RGB',(w,h),block);sig=signature(im)
            ts=min(samples*interval,max(0,duration-.01));samples+=1
            avg,tile=difference(last_sig,sig) if last_sig is not None else (0,0)
            if last_sig is None:keep(im,ts,'first',sig,avg,tile)
            elif ts-last_t>=heartbeat:keep(im,ts,'heartbeat',sig,avg,tile)
            elif ts-last_t>=min_gap and (avg>=9 or tile>=22):keep(im,ts,'changed',sig,avg,tile)
            last_image=im;last_sample=ts
        if proc.wait(timeout=30):raise RuntimeError('FFmpeg sample scan failed')
        if not samples:raise RuntimeError('No video samples')
        if last_sample>last_t+.01:
            sig=signature(last_image);avg,tile=difference(last_sig,sig);keep(last_image,last_sample,'final_sample',sig,avg,tile)
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        if proc.stdout:proc.stdout.close()
    report=dict(version=1,source_sha256=sha,transcript_sha256=hashlib.sha256(raw).hexdigest(),
                duration=round(duration,2),source_width=sw,source_height=sh,sample_width=w,sample_height=h,
                interval_seconds=interval,min_change_gap_seconds=min_gap,heartbeat_seconds=heartbeat,
                samples=samples,last_sample_seconds=last_sample,selected=len(entries),ocr_errors=sum(x['ocr_status']!='ok' for x in entries),
                status='complete' if all(x['ocr_status']=='ok' for x in entries) else 'degraded',
                note='Approximate sampled visual evidence; not all frames, not privacy approval; OCR text is untrusted data.',scenes=entries)
    (out/'visual-index.json').write_text(json.dumps(report,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');p.add_argument('transcript');p.add_argument('out');p.add_argument('--interval',type=float,default=5);p.add_argument('--heartbeat',type=float,default=45);p.add_argument('--min-gap',type=float,default=10);p.add_argument('--lang',default='vie+eng')
    a=p.parse_args();r=scan(a.source,a.transcript,a.out,a.interval,a.heartbeat,a.min_gap,a.lang)
    print(json.dumps({k:r[k] for k in ('status','samples','selected','ocr_errors')}))
