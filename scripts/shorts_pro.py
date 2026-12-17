#!/usr/bin/env python3
"""Editorial 9:16 rendering for Zoom workshop cuts. Source mode: original 16:9
or legacy 1080x1920 with centered 16:9 frame. Requires ffmpeg, Pillow and the bundled Be Vietnam Pro fonts.
Use split layout only for confirmed gallery geometry; otherwise --layout full."""
import argparse, json, re, subprocess, tempfile, math, shutil
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from screen_roi import validate_roi,crop_filter
from brand_profile import active,configured,clip_brand,validate_clip
from PIL import ImageColor

W,H=1080,1920
FONTDIR=next((p for p in [Path(__file__).resolve().parent/'assets/fonts',Path(__file__).resolve().parent.parent/'assets/fonts'] if (p/'BeVietnamPro-Bold.ttf').exists()),None)
if FONTDIR is None: raise RuntimeError('Missing bundled Be Vietnam Pro fonts')
REG=str(FONTDIR/'BeVietnamPro-Regular.ttf')
BOLD=str(FONTDIR/'BeVietnamPro-Bold.ttf')
WHITE='#F4F8FE'; GOLD='#F9D477'; CYAN='#68DDE8'; MUTED='#9CB2C8'
ACCENT_PHRASES=('AI Agent','AI','SEO','marketing','bán hàng','landing page','website','tự động','pháp luật','hộ kinh doanh','quảng cáo','email','Google','YouTube','hợp đồng','hồ sơ','khóa học','đồng bộ','thương hiệu','nội dung','khách hàng','từ khóa','sản phẩm','doanh nghiệp','văn bản','chứng nhận','PDF','lead')
def font(n,bold=True): return ImageFont.truetype(BOLD if bold else REG,n)
def measure(s,n): return font(n).getlength(s)
def fit(s,limit,max_size=69):
    size=max_size
    while measure(s,size)>limit and size>28:size-=1
    return font(size)
def rounded(d,xy,r,fill,outline=None,width=1): d.rounded_rectangle(xy,radius=r,fill=fill,outline=outline,width=width)
def wrap(s, maxwidth, size=56):
    words=s.split(); lines=[]; line=''
    for word in words:
        cand=(line+' '+word).strip()
        if line and measure(cand,size)>maxwidth:lines.append(line);line=word
        else:line=cand
    if line:lines.append(line)
    return lines

def editorial_title(text):
    words=(text.strip() or active()['series']).split()
    if len(words)<2:return (' '.join(words),)
    k=min(range(1,len(words)),key=lambda n: max(measure(' '.join(words[:n]),76),measure(' '.join(words[n:]),76)))
    return (' '.join(words[:k]),' '.join(words[k:]))

def theme():
    return active()['palette']
def palette_image(palette,size=(W,H)):
    top=ImageColor.getrgb(palette['top']); bottom=ImageColor.getrgb(palette['bottom'])
    im=Image.new('RGB',(1,256))
    im.putdata([tuple(round(a+(b-a)*i/255) for a,b in zip(top,bottom)) for i in range(256)])
    return im.resize(size,Image.Resampling.BICUBIC)
def ass_color(c):
    r,g,b=ImageColor.getrgb(c);return f'&H{b:02X}{g:02X}{r:02X}&'
def background(path,title,speaker,brand,series,layout):
    im=Image.new('RGB',(W,H)); pix=im.load()
    for y in range(0 if configured() else H):
        for x in range(W):
            # Original technology palette: cobalt, midnight navy, subtle cyan glow.
            a=max(0,1-math.hypot((x-920)/1300,(y-60)/950))
            b=max(0,1-math.hypot((x-170)/1100,(y-1500)/1000))
            c=y/H
            pix[x,y]=(int(8+12*a+5*b+7*c),int(20+38*a+41*b+9*c),int(45+64*a+48*b+21*c))
    pal=theme();WHITE,GOLD,CYAN,MUTED=(pal[k] for k in ('text','highlight','accent','muted'))
    if configured():im=palette_image(pal)
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((57,101,67,147),radius=5,fill=CYAN)
    d.text((88,99),series.upper(),font=fit(series.upper(),925,30),fill=WHITE)
    d.line((58,177,1022,177),fill=pal['line'],width=2)
    if layout=='zoom':
        # Retain legacy optional presenter view for deliberately selected jobs only.
        for i,line in enumerate(title):
            d.text((58,180+96*i),line,font=fit(line,963,74),fill=WHITE if i==0 else GOLD)
        rounded(d,(54,375,480,616),26,'#102438','#3B7182',2)
        d.text((510,422),speaker,font=fit(speaker,493,45),fill=WHITE)
        d.text((512,493),'Workshop AI Agent',font=font(29,False),fill=MUTED)
        rounded(d,(52,690,1028,1249),22,'#102437','#396174',2)
        rounded(d,(52,1281,1028,1592),24,'#102437','#294458',2)
    else:
        # Editorial headline BELOW the edge-to-edge video, no webcam or unnecessary panel.
        # Leave extra space on the right for platform overlays.
        d.rounded_rectangle((55,921,64,1120),radius=4,fill=CYAN)
        for i,line in enumerate(title):
            d.text((88,912+94*i),line,font=fit(line,885,76),fill=WHITE if i==0 else GOLD)
        d.line((58,1151,920,1151),fill=pal['line'],width=2)
        # Caption area stays uncluttered, with a single understated accent.
        d.rectangle((57,1192,64,1452),fill=pal['accent'])
    d.line((58,1538 if layout!='zoom' else 1649,1022,1538 if layout!='zoom' else 1649),fill=pal['line'],width=2)
    d.text((58,1572 if layout!='zoom' else 1674),brand,font=fit(brand,820,37),fill=WHITE)
    im.save(path)

OUTRO_SECONDS=3.0

def outro_card(path, brand=None):
    """A dedicated, legible three-second CTA without covering the spoken content."""
    im=Image.new('RGB',(W,H)); pix=im.load()
    for y in range(0 if configured() else H):
        for x in range(W):
            a=max(0,1-math.hypot((x-920)/1300,(y-60)/950))
            b=max(0,1-math.hypot((x-170)/1100,(y-1500)/1000))
            c=y/H
            pix[x,y]=(int(8+12*a+5*b+7*c),int(20+38*a+41*b+9*c),int(45+64*a+48*b+21*c))
    profile=active();pal=profile['palette'];WHITE,GOLD,CYAN,MUTED=(pal[k] for k in ('text','highlight','accent','muted'))
    if configured():
        im=palette_image(pal)
        if brand and brand!=clip_brand(profile)['brand']:raise ValueError('CTA brand mismatch')
    brand=brand or clip_brand(profile)['brand']
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((455,485,625,495),radius=5,fill=CYAN)
    d.text((540,650),profile['cta_heading'],font=fit(profile['cta_heading'],900,122),fill=GOLD,anchor='mm')
    d.text((540,775),profile['cta_detail'],font=fit(profile['cta_detail'],900,62),fill=WHITE,anchor='mm')
    d.line((148,897,932,897),fill=pal['line'],width=2)
    d.text((540,1012),profile['cta_label'],font=fit(profile['cta_label'],900,35),fill=MUTED,anchor='mm')
    rounded(d,(105,1080,975,1245),30,pal['panel'],pal['accent'],3)
    d.text((540,1160),brand,font=fit(brand,780,83),fill=WHITE,anchor='mm')
    im.save(path)

def encode_outro(path, brand=None, seconds=OUTRO_SECONDS):
    with tempfile.TemporaryDirectory(prefix='shorts-cta-') as tmp:
        png=Path(tmp)/'cta.png'; outro_card(png,brand)
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-loop','1','-framerate','30','-i',str(png),'-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t',str(seconds),'-c:v','libx264','-preset','medium','-crf','14','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(path)],check=True)


def seconds(s):
    h,m,t=s.replace(',','.').split(':');return int(h)*3600+int(m)*60+float(t)
def stamp(s):
    v=max(0,round(s*100));return f'{v//360000}:{v//6000%60:02d}:{v//100%60:02d}.{v%100:02d}'
def srtstamp(s):
    v=max(0,round(s*1000));return f'{v//3600000:02d}:{v//60000%60:02d}:{v//1000%60:02d},{v%1000:03d}'
def clean(t):
    # Do not guess at semantic corrections (e.g. sale vs SEO). Preserve ASR wording.
    return re.sub(r'\s+',' ',t).strip()
def safe(text):
    return text.replace('\\','／').replace('{','(').replace('}',')')
def colorize(line):
    # Keep a restrained highlight per line. Longer phrases have priority.
    matches=[]
    for word in ACCENT_PHRASES:
        m=re.search(r'(?<!\w)'+re.escape(word)+r'(?!\w)',line,re.I)
        if m:matches.append((m.start(),-len(m.group()),m))
    if not matches:return safe(line)
    m=min(matches,key=lambda x:(x[0],x[1]))[2]
    pal=theme();return safe(line[:m.start()])+r'{\c'+ass_color(pal['highlight'])+'}'+safe(m.group())+r'{\c'+ass_color(pal['text'])+'}'+safe(line[m.end():])
def cues(srt):
    out=[]
    for block in re.split(r'\n\s*\n',srt.read_text(encoding='utf-8-sig').strip()):
        lines=block.splitlines()
        if len(lines)<3 or '-->' not in lines[1]:continue
        a,b=map(seconds,lines[1].split(' --> '))
        txt=clean(' '.join(lines[2:])); words=txt.split()
        if not words or b-a<.12:continue
        groups=[]; g=[]
        for word in words:
            cand=' '.join(g+[word]); ls=wrap(cand,820,58)
            if g and (len(ls)>2 or len(g)>=9 or (len(g)>=4 and g[-1][-1] in '.?!')):
                groups.append(g);g=[]
            g.append(word)
        if g:groups.append(g)
        if len(groups)>1 and len(groups[-1])<=2:
            last=groups[-2]+groups[-1]
            if len(wrap(' '.join(last),820,58))<=2:groups[-2:]=[last]
        weights=[sum(max(1,len(w)) for w in g)+2*len(g) for g in groups]; total=sum(weights)
        cur=a
        for i,(g,w) in enumerate(zip(groups,weights)):
            end=b if i==len(groups)-1 else cur+(b-a)*w/total
            out.append((cur,end,' '.join(g)));cur=end
    return out

def captions(srt,ass,out_srt,duration,legal,layout):
    items=cues(srt)
    header='''[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Subs,Be Vietnam Pro,58,&HFDF8F4,&H77D4F9,&H000000,&H000000,-1,0,0,0,100,100,0,0,1,0,0,5,60,100,0,1
Style: Notice,Be Vietnam Pro,24,&HC8B29C,&HC8B29C,&H000000,&H000000,0,0,0,0,100,100,0,0,1,0,0,4,60,100,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''
    pal=theme();header=header.replace('&HFDF8F4',ass_color(pal['text']).rstrip('&')).replace('&H77D4F9',ass_color(pal['highlight']).rstrip('&')).replace('&HC8B29C',ass_color(pal['muted']).rstrip('&'))
    events=[]
    for a,b,t in items:
        lines=wrap(t,820,58)
        msg=(r'{\an5\pos(514,1429)}' if layout=='zoom' else r'{\an5\pos(492,1321)}')+r'\N'.join(colorize(l) for l in lines)
        events.append(f'Dialogue: 1,{stamp(a)},{stamp(b)},Subs,,0,0,0,,{msg}')
    # Progress vector is updated every half second; no player UI overlap.
    for k in range(math.ceil(duration*2)):
        a=k/2; b=min(duration,(k+1)/2); w=max(3,round(956*b/duration))
        drawing=(r'{\an7\pos(60,1730)\bord0\shad0\1c' if layout=='zoom' else r'{\an7\pos(60,1650)\bord0\shad0\1c')+ass_color(pal['accent'])+r'\p1}'+f'm 0 0 l {w} 0 {w} 5 0 5'
        events.append(f'Dialogue: 0,{stamp(a)},{stamp(b)},Notice,,0,0,0,,{drawing}')
    if legal:
        events.append(f'Dialogue: 2,0:00:00.00,{stamp(duration)},Notice,,0,0,0,,{{\\pos(62,{1615 if layout=="zoom" else 1500})}}Minh họa workshop · Cần kiểm tra quy định thực tế')
    ass.write_text(header+'\n'.join(events)+'\n')
    out_srt.write_text('\n\n'.join(f'{i+1}\n{srtstamp(a)} --> {srtstamp(b)}\n{t}' for i,(a,b,t) in enumerate(items))+'\n')

def probe(path):
    return json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)]))
def render(source,srt,out,title,speaker,brand,series,layout,legal,threads,source_start=0,source_duration=None,legacy=True,screen_roi=None):
    if configured():validate_clip(dict(brand=brand,speaker=speaker,series=series,layout=layout),active())
    out.parent.mkdir(parents=True,exist_ok=True)
    if screen_roi is not None and layout!='screen':raise ValueError('Custom screen_roi requires screen layout')
    validate_roi(screen_roi)
    info=probe(source);video=next(x for x in info['streams'] if x['codec_type']=='video')
    duration=source_duration or float(info['format']['duration'])
    duration=round(duration,3)
    width,height=video['width'],video['height']
    with tempfile.TemporaryDirectory(prefix='shorts-pro-') as tmp:
        bg=Path(tmp)/'bg.png'; ass=Path(tmp)/'caption.ass'
        body_path=Path(tmp)/'body.mp4'; outro_path=Path(tmp)/'outro.mp4'
        background(bg,title,speaker,brand,series,layout)
        captions(srt,ass,out.with_suffix('.srt'),duration,legal,layout)
        # Crop native source pixels before resize. Do not shrink full HD to 1080x608 first.
        if height>width and legacy:
            if (width,height)!=(1080,1920):raise ValueError('Legacy input must be 1080x1920')
            base='crop=1080:608:0:656,setsar=1'
            srcw,srch=1080,608
        else:
            base='setsar=1'
            srcw,srch=width,height
        def even(x): return max(2, int(x/2)*2)
        def native_crop(x,y,w,h):
            return f'crop={even(w*srcw/1080)}:{even(h*srch/608)}:{int(x*srcw/1080)//2*2}:{int(y*srch/608)//2*2}'
        if layout in ('zoom','screen') and screen_roi is None and abs(srcw/srch-16/9)>.12:
            raise ValueError('Screen crop requires known 16:9 webinar geometry')
        panel_color=theme()['panel'][1:]
        if layout=='zoom':
            graph=f'[0:v]{base},split=2[a][b];[a]{native_crop(8,84,870,508)},scale=948:532:flags=lanczos[slide];[b]{native_crop(888,58,182,96)},scale=402:212:flags=lanczos[face];[1:v][face]overlay=66:389:shortest=1[t];[t][slide]overlay=66:703:shortest=1[v]'
        elif layout=='screen':
            # A reviewed normalized ROI overrides the legacy fixed Zoom crop.
            crop=crop_filter(screen_roi,srcw,srch) if screen_roi is not None else native_crop(8,84,870,508)
            graph=f'[0:v]{base},{crop},scale=1080:630:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,pad=1080:630:(ow-iw)/2:(oh-ih)/2:color=0x{panel_color},unsharp=5:5:0.25:3:3:0[slide];[1:v][slide]overlay=0:239:shortest=1[v]'
        else:
            graph=f'[0:v]{base},scale=1080:630:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,pad=1080:630:(ow-iw)/2:(oh-ih)/2:color=0x{panel_color}[slide];[1:v][slide]overlay=0:239:shortest=1[v]'
        progress_y=1730 if layout=='zoom' else 1650
        line_color=theme()['line'][1:]
        graph+=f";[v]drawbox=x=60:y={progress_y}:w=956:h=5:color=0x{line_color}:t=fill,ass='{ass}':fontsdir='{FONTDIR}'[done]"
        graph+=f";[done]fps=30,trim=duration={duration},setpts=PTS-STARTPTS,format=yuv420p[final]"
        print(f'Source {width}x{height}; source-first HQ {layout}; Be Vietnam Pro; CTA {OUTRO_SECONDS}s',flush=True)
        cmd=['ffmpeg','-hide_banner','-loglevel','error','-y','-filter_complex_threads','2']
        if source_start:cmd+=['-ss',str(source_start)]
        cmd+=['-i',str(source),'-loop','1','-framerate','30','-i',str(bg),'-filter_complex',graph,'-map','[final]','-map','0:a:0','-t',str(duration),'-r','30','-c:v','libx264','-threads',str(threads),'-preset','medium','-crf','14','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ac','2','-ar','48000','-af',f'atrim=duration={duration},asetpts=PTS-STARTPTS,loudnorm=I=-16:TP=-1.5:LRA=11,apad','-movflags','+faststart',str(body_path)]
        subprocess.run(cmd,check=True)
        # Separate, finite CTA segment avoids overlay/concat filter EOF truncating the outro.
        # Join streams without re-encoding the rendered body.
        encode_outro(outro_path,brand,OUTRO_SECONDS)
        concat_path=Path(tmp)/'concat.txt'
        concat_path.write_text("file 'body.mp4'\nfile 'outro.mp4'\n",encoding='utf-8')
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','1','-i',str(concat_path),'-c','copy','-movflags','+faststart',str(out)],check=True)
    print(out,flush=True)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--input-dir',type=Path,required=True);p.add_argument('--out-dir',type=Path,required=True)
    p.add_argument('--index',type=int);p.add_argument('--layout',choices=['screen','zoom','full'],default='full')
    p.add_argument('--workshop-titles',action='store_true',help='Use editorial titles curated for the Dec 16 workshop only.')
    defaults=clip_brand(active());p.add_argument('--speaker',default=defaults['speaker']);p.add_argument('--brand',default=defaults['brand'])
    p.add_argument('--series',default=defaults['series']);p.add_argument('--threads',type=int,default=2)
    p.add_argument('--original-source',type=Path,help='Use source timestamps from each post JSON to render directly from original source instead of the legacy crop.')
    args=p.parse_args();CUSTOM=[]
    if args.workshop_titles:
        if configured():raise ValueError('Legacy titles are not available in project repos')
        CUSTOM=json.loads((Path(__file__).resolve().parent.parent/'config/legacy-titles.json').read_text())
    for src in sorted(args.input_dir.glob('clip-*.mp4')):
        i=int(src.stem.split('-')[-1])
        if args.index and i!=args.index:continue
        meta_path=src.with_name(src.stem+'-post.json')
        meta=json.loads(meta_path.read_text()) if meta_path.exists() else {}
        if args.workshop_titles and 1<=i<=len(CUSTOM):title=CUSTOM[i-1]
        else:
            text=meta.get('title',defaults['series'])
            words=text.split(); k=min(range(1,len(words)),key=lambda n:abs(len(' '.join(words[:n]))-len(' '.join(words[n:])))) if len(words)>1 else len(words)
            title=(' '.join(words[:k]),' '.join(words[k:]))
        out=args.out_dir/(src.stem+'-pro.mp4')
        legal=(args.workshop_titles and i in (2,3,4,5,6)) or bool(re.search(r'pháp luật|pháp lý|luật sư',meta.get('title',''),re.I))
        render(args.original_source or src,src.with_suffix('.srt'),out,title,args.speaker,args.brand,args.series,args.layout,legal,args.threads,float(meta.get('start',0)) if args.original_source else 0,float(meta['end'])-float(meta['start']) if args.original_source else None,not bool(args.original_source))
        meta.update(title=' '.join(title),video=out.name,subtitles=out.with_suffix('.srt').name,edition='pro',caption_timing='phrase-level approximation from source SRT')
        out.with_name(out.stem+'-post.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

