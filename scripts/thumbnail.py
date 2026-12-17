"""Original branded covers from the actual approved 9:16 video frame, no synthetic claims."""
from __future__ import annotations
import io
import math
import subprocess
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont,ImageOps
from brand_profile import configured,active
from shorts_pro import palette_image

FONTDIR=Path(__file__).resolve().parent.parent/'assets/fonts'
REG=FONTDIR/'BeVietnamPro-Regular.ttf';BOLD=FONTDIR/'BeVietnamPro-Bold.ttf'
BG=(9,23,49);WHITE='#F4F8FE';GOLD='#F9D477';CYAN='#68DDE8';MUTED='#A8BDD2'

def font(size,bold=True):return ImageFont.truetype(str(BOLD if bold else REG),size)
def gradient(w,h):
    if configured():return palette_image(active()["palette"],(w,h))
    # Native-resolution dark technology palette; small gradient map upscale avoids slow loops.
    small=Image.new('RGB',(64,64));pix=small.load()
    for y in range(64):
        for x in range(64):
            a=max(0,1-math.hypot((x-52)/69,(y-8)/60));b=max(0,1-math.hypot((x-6)/58,(y-55)/57))
            pix[x,y]=(int(8+15*a+8*b),int(18+33*a+43*b),int(40+52*a+53*b))
    return small.resize((w,h),Image.Resampling.BICUBIC)

def wrap_words(text,f,width):
    words=text.split();rows=[];current=''
    for word in words:
        if f.getlength(word)>width:
            # Shorten only at the display boundary, not the metadata.
            piece=''
            for ch in word:
                if piece and f.getlength(piece+ch)>width:
                    if current:rows.append(current);current=''
                    rows.append(piece);piece=ch
                else:piece+=ch
            word=piece
        candidate=(current+' '+word).strip()
        if current and f.getlength(candidate)>width:rows.append(current);current=word
        else:current=candidate
    if current:rows.append(current)
    return rows

def title_layout(text,width,height,max_lines,max_font,min_font):
    for size in range(max_font,min_font-1,-2):
        f=font(size);rows=wrap_words(text,f,width)
        if len(rows)<=max_lines and all(f.getlength(r)<=width for r in rows) and (size+int(size*.2))*len(rows)<=height:
            return f,rows,size+int(size*.2)
    # Explicitly fail rather than ship a clipped/inaccurately truncated title.
    raise ValueError('Full title cannot fit cover safely; shorten the editorial title and re-review metadata.')

def source_frame(video,seconds):
    r=subprocess.run(['ffmpeg','-v','error','-ss',f'{seconds:.3f}','-i',str(video),'-frames:v','1','-f','image2pipe','-vcodec','png','-'],capture_output=True,timeout=30)
    if r.returncode or not r.stdout:raise RuntimeError('Could not extract approved cover frame')
    with Image.open(io.BytesIO(r.stdout)) as im:fr=im.convert('RGB')
    if fr.size!=(1080,1920):raise ValueError('Expected 1080x1920 rendered frame')
    return fr

def image_panel(im,rect,screenshot):
    x,y,w,h=rect
    img=ImageOps.contain(screenshot,(w,h),Image.Resampling.LANCZOS)
    pal=active()['palette'];d=ImageDraw.Draw(im);d.rounded_rectangle((x-7,y-7,x+w+7,y+h+7),radius=22,fill=pal['panel'],outline=pal['line'],width=2)
    im.paste(img,(x+(w-img.width)//2,y+(h-img.height)//2))

def draw_title(d,xy,text,width,height,max_lines,max_font,min_font):
    pal=active()["palette"];GOLD,WHITE=pal["highlight"],pal["text"]
    f,rows,step=title_layout(text,width,height,max_lines,max_font,min_font);x,y=xy
    for i,row in enumerate(rows):d.text((x,y+i*step),row,font=f,fill=GOLD if i==len(rows)-1 and len(rows)>1 else WHITE,anchor='lt')
    return y+len(rows)*step

def vertical_cover(panel,title,brand,website):
    p=active();pal=p["palette"];CYAN,WHITE=pal["accent"],pal["text"]
    im=gradient(1080,1920);d=ImageDraw.Draw(im)
    d.rounded_rectangle((66,156,78,218),radius=6,fill=CYAN)
    d.text((100,159),brand,font=font(38),fill=WHITE,anchor='lt')
    d.line((66,256,1014,256),fill=pal['line'],width=2)
    image_panel(im,(72,340,936,560),panel)
    d=ImageDraw.Draw(im);d.rounded_rectangle((66,986,76,1488),radius=5,fill=CYAN)
    draw_title(d,(104,992),title,880,490,4,80,38)
    d.line((66,1560,1014,1560),fill=pal['line'],width=2)
    d.text((72,1618),website.removeprefix('https://'),font=font(46),fill=WHITE,anchor='lt')
    return im

def wide_cover(panel,title,brand,website):
    p=active();pal=p["palette"];CYAN,WHITE,MUTED=pal["accent"],pal["text"],pal["muted"]
    im=gradient(1280,720);d=ImageDraw.Draw(im)
    d.rounded_rectangle((52,54,61,100),radius=4,fill=CYAN)
    d.text((76,56),brand,font=font(28),fill=WHITE,anchor='lt')
    d.line((52,120,1228,120),fill=pal['line'],width=2)
    draw_title(d,(54,164),title,500,440,5,58,28)
    image_panel(im,(604,181,610,350),panel)
    d=ImageDraw.Draw(im);d.line((52,626,1228,626),fill=pal['line'],width=2)
    d.text((54,647),website.removeprefix('https://'),font=font(27),fill=MUTED,anchor='lt')
    return im

def create_thumbnails(video,out,title,brand,website,seconds):
    """Uses only the known Pro full/screen editorial panel.
    Caller validates the video hash. Draft image still needs visual/privacy review."""
    if configured():
        p=active()
        if (brand,website)!=(p["name"],p["website"]):raise ValueError("Cover brand mismatch")
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    fr=source_frame(video,seconds)
    # V2.4 consumes Pro videos; use native panel coordinates from shorts_pro.py, not a stock image.
    panel=fr.crop((0,239,1080,869))
    paths=[out/'cover-9x16.jpg',out/'thumbnail-16x9.jpg']
    vertical_cover(panel,title,brand,website).save(paths[0],quality=94,subsampling=0)
    wide_cover(panel,title,brand,website).save(paths[1],quality=94,subsampling=0)
    return paths
