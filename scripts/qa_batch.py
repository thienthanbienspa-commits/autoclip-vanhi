#!/usr/bin/env python3
"""Per-clip technical QC including decode & captions. Incomplete batches remain recoverable."""
from __future__ import annotations
import argparse
import json
import math
import re
import subprocess
from pathlib import Path
from source_identity import sha256_file, valid_sha

STAMP=r"(\d{2,}):(\d{2}):(\d{2})[,.](\d{3})"
TIMING=re.compile(rf"^{STAMP}\s+-->\s+{STAMP}$")

def safe_file(folder,name):
    if not isinstance(name,str) or Path(name).name!=name or name in ('.','..'):raise ValueError("Invalid artifact filename")
    path=folder/name
    if not path.is_file() or path.is_symlink() or path.stat().st_size==0:raise ValueError(f"Missing/empty artifact: {name}")
    return path

def read_srt(path,body):
    raw=path.read_text(encoding='utf-8-sig').strip()
    blocks=re.split(r'\n\s*\n',raw)
    prev=0.0;first=None;last=0.0;overlaps=0;gaps=[]
    def time(g):
        h,m,s,ms=map(int,g)
        if m>=60 or s>=60:raise ValueError("Invalid SRT timestamp")
        return h*3600+m*60+s+ms/1000
    for i,block in enumerate(blocks,1):
        lines=block.splitlines()
        if len(lines)<3 or not lines[0].isdigit() or not any(x.strip() for x in lines[2:]):raise ValueError(f"Invalid SRT cue {i}")
        m=TIMING.fullmatch(lines[1].strip())
        if not m:raise ValueError(f"Invalid timing in cue {i}")
        a,b=time(m.groups()[:4]),time(m.groups()[4:])
        if not 0<=a<b<=body+.15:raise ValueError(f"SRT cue outside clip body: {i}")
        if a<prev-.12:overlaps+=1
        if first is not None and a-prev>=5:gaps.append([round(prev,3),round(a,3)])
        if first is None:first=a
        prev=max(prev,b);last=max(last,b)
    return {'cues':len(blocks),'first':first,'last':last,'overlaps':overlaps,'internal_gaps_over_5s':gaps}

def process(cmd,timeout=240):
    r=subprocess.run(cmd,capture_output=True,text=True,timeout=timeout)
    if r.returncode:raise RuntimeError(f"{Path(cmd[0]).name} failed ({r.returncode})")
    return r

def preview(path,body,outro,target):
    """Private contact sheet for human/Hermes review, not proof of visual correctness."""
    from PIL import Image, ImageDraw
    import io
    points=[max(0,body*.08),body*.5,max(0,body*.92)]
    if outro:points.append(body+outro*.5)
    sheet=Image.new('RGB',(270*len(points),510),'#18202a')
    draw=ImageDraw.Draw(sheet)
    for i,t in enumerate(points):
        r=subprocess.run(['ffmpeg','-v','error','-ss',f'{t:.3f}','-i',str(path),'-frames:v','1','-vf','scale=270:480:force_original_aspect_ratio=decrease','-f','image2pipe','-vcodec','mjpeg','-'],capture_output=True,timeout=30)
        if r.returncode or not r.stdout:raise RuntimeError("Review preview extraction failed")
        with Image.open(io.BytesIO(r.stdout)) as im:
            sheet.paste(im,(i*270+(270-im.width)//2,(480-im.height)//2))
        draw.text((i*270+8,488),f'{t:.1f}s'+(' CTA' if i==3 else ''),fill='white')
    sheet.save(target,quality=85)

def check_clip(folder,m,c,previews=False,decode=True):
    i=c['index']
    path=safe_file(folder,c['video']);p=json.loads(safe_file(folder,c['post']).read_text())
    for key in ('index','start','end','video','subtitles'):
        if p.get(key)!=c.get(key):raise ValueError(f"Post/manifest mismatch: {key}")
    if m.get('brand_sha256') and any(p.get(k)!=m.get(k) for k in ('project_id','brand_sha256')):raise ValueError('Post brand identity mismatch')
    source_duration=float(c['end'])-float(c['start']);outro=float(p.get('outro_seconds',0))
    expected=source_duration+outro
    if not math.isfinite(expected) or source_duration<=0 or not 0<=outro<=10 or abs(float(p['duration'])-expected)>.11:raise ValueError("Metadata duration mismatch")
    info=json.loads(process(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],30).stdout)
    v=next((s for s in info['streams'] if s['codec_type']=='video'),None)
    a=next((s for s in info['streams'] if s['codec_type']=='audio'),None)
    if not v or not a:raise ValueError("Missing video/audio")
    actual=float(info['format']['duration'])
    if not math.isfinite(actual) or abs(actual-expected)>.30:raise ValueError(f"Duration {actual:.2f}s != expected {expected:.2f}s")
    for stream in (v,a):
        if stream.get('duration') not in (None,'N/A') and abs(float(stream['duration'])-expected)>.35:raise ValueError("Audio/video streams do not align with expected duration")
    if m.get('aspect')=='vertical' and p.get('style')=='pro':
        if (v['width'],v['height'])!=(1080,1920) or v['codec_name']!='h264' or a['codec_name']!='aac' or outro!=3 or v.get('pix_fmt')!='yuv420p':
            raise ValueError("HQ stream/CTA metadata mismatch")
        nr,dr=map(int,v.get('avg_frame_rate','0/1').split('/'))
        if dr==0 or abs(nr/dr-30)>.1:raise ValueError("HQ frame rate mismatch")
    warning=[]
    subs=None
    if c.get('subtitles'):
        subs=read_srt(safe_file(folder,c['subtitles']),source_duration)
        if subs['overlaps']:warning.append('subtitle_overlap_needs_review')
        if subs.get('internal_gaps_over_5s'):warning.append('long_internal_uncaptioned_gap_needs_review')
        if subs['first']>5 or source_duration-subs['last']>5:warning.append('long_uncaptioned_edge_needs_review')
        if c.get('raw_subtitles'):read_srt(safe_file(folder,c['raw_subtitles']),source_duration)
    elif p.get('subtitle_status')=='machine_asr_refresh_needs_review':raise ValueError("Fresh subtitles missing")
    else:warning.append('no_subtitles')
    caption_review_count=0
    if c.get('caption_review'):
        hints=json.loads(safe_file(folder,c['caption_review']).read_text(encoding='utf-8'))
        if hints.get('automatic_replacements') is not False:raise ValueError("Unexpected automatic subtitle replacement")
        caption_review_count=len(hints.get('findings',[]))
        if caption_review_count:warning.append('glossary_hints_need_review')
    if decode:
        process(['ffmpeg','-v','error','-xerror','-threads','2','-i',str(path),'-map','0:v:0','-map','0:a:0','-f','null','-'],240)
    # Audio body only; exclude the intentional silent outro.
    vol=process(['ffmpeg','-hide_banner','-nostats','-i',str(path),'-t',f'{source_duration:.3f}','-vn','-af','volumedetect','-f','null','-'],120).stderr
    peak=re.search(r'max_volume:\s*(-?[\d.]+) dB',vol)
    mean=re.search(r'mean_volume:\s*(-?[\d.]+) dB',vol)
    peak_db=float(peak.group(1)) if peak else None
    mean_db=float(mean.group(1)) if mean else None
    if peak_db is None or peak_db<=-55:raise ValueError("Audio body silent or level unavailable")
    if peak_db>=-.1:warning.append('near_full_scale_audio')
    if mean_db is not None and mean_db<-35:warning.append('quiet_audio_needs_review')
    result=dict(index=i,video=path.name,seconds=round(actual,3),width=v['width'],height=v['height'],audio=a['codec_name'],
                size=path.stat().st_size,sha256=sha256_file(path),passed=bool(decode),warnings=warning,subtitles=subs,
                peak_db=peak_db,mean_db=mean_db,start=c['start'],end=c['end'],caption_review_count=caption_review_count)
    result['post_sha256']=sha256_file(folder/c['post'])
    if subs:result['srt_sha256']=sha256_file(folder/c['subtitles'])
    if c.get('raw_subtitles'):result['raw_srt_sha256']=sha256_file(folder/c['raw_subtitles'])
    if previews:
        try:
            target=folder/f'review-{i:02d}.jpg'
            preview(path,source_duration,outro,target)
            result['preview']=target.name
        except Exception:
            warning.append('preview_failed_needs_manual_review')
    return result

def check(folder,expected,offset=0,expected_indices=None,previews=False,decode=True,expected_plan=None,expected_source=None):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    ids=expected_indices if expected_indices is not None else list(range(offset+1,offset+expected+1))
    report=dict(version=2,expected=expected,expected_indices=ids,offset=offset,checked=[],failed=[],passed=False,
                publication_status='requires_editorial_visual_privacy_review')
    try:
        if len(ids)!=expected or ids!=sorted(set(ids)):raise ValueError("Invalid expected indices")
        m=json.loads((folder/'manifest.json').read_text())
        report.update(plan_sha256=m.get('plan_sha256'),source_sha256=m.get('source_sha256'),source_url=m.get('video_url'))
        from brand_profile import configured,digest
        p=configured()
        if p:
            if m.get('project_id')!=p['project_id'] or m.get('brand_sha256')!=digest(p):raise ValueError('Manifest brand identity mismatch')
            report.update(project_id=p['project_id'],brand_sha256=digest(p))
        if expected_plan and report['plan_sha256']!=expected_plan:raise ValueError("Plan fingerprint mismatch")
        if expected_source and report['source_sha256']!=expected_source:raise ValueError("Source fingerprint mismatch")
        if expected_plan and not valid_sha(report['source_sha256']):raise ValueError("Missing source fingerprint")
        clips=m['clips'];actual=[c['index'] for c in clips]
        if m.get('expected_indices',ids)!=ids or len(actual)!=len(set(actual)) or any(i not in ids for i in actual) or len(actual)!=m.get('clip_count'):raise ValueError("Wrong manifest indices/count")
        entries={c['index']:c for c in clips}
        prior={c['index']:c for c in m.get('failed',[])}
        for i in ids:
            if i not in entries:
                report['failed'].append(dict(index=i,error=prior.get(i,{}).get('error','Clip missing')))
                continue
            try:report['checked'].append(check_clip(folder,m,entries[i],previews,decode))
            except Exception as e:report['failed'].append(dict(index=i,error=str(e)[:400]))
        report['passed']=bool(decode and not report['failed'] and len(report['checked'])==expected and m.get('status','completed')=='completed')
    except Exception as exc:
        report['error']=str(exc)
    finally:
        tmp=folder/'qa.tmp';tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2));tmp.replace(folder/'qa.json')
    return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder');p.add_argument('--expected',type=int,required=True);p.add_argument('--offset',type=int,default=0)
    p.add_argument('--indices');p.add_argument('--previews',action='store_true')
    p.add_argument('--plan-sha256');p.add_argument('--source-sha256')
    a=p.parse_args();r=check(a.folder,a.expected,a.offset,json.loads(a.indices) if a.indices else None,a.previews,True,a.plan_sha256,a.source_sha256)
    print(json.dumps({'checked':len(r['checked']),'failed':r['failed'],'passed':r['passed'],'error':r.get('error')},ensure_ascii=False))
    if not r['passed']:raise SystemExit(1)
