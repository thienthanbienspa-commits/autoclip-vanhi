"""Validated normalized crop geometry. Selection is explicit/editor-reviewed, never guessed."""
import math

def validate_roi(roi):
    if roi is None:return None
    if not isinstance(roi,list) or len(roi)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in roi):raise ValueError('screen_roi must be [x,y,width,height] normalized fractions')
    x,y,w,h=map(float,roi)
    if not (0<=x<1 and 0<=y<1 and .10<=w<=1 and .10<=h<=1 and x+w<=1+1e-8 and y+h<=1+1e-8):raise ValueError('screen_roi outside source bounds or too small')
    return [x,y,w,h]

def crop_filter(roi,srcw,srch):
    x,y,w,h=validate_roi(roi)
    left=int(x*srcw)//2*2;top=int(y*srch)//2*2
    right=min(srcw//2*2,int((x+w)*srcw)//2*2)
    bottom=min(srch//2*2,int((y+h)*srch)//2*2)
    if right-left<2 or bottom-top<2:raise ValueError('screen_roi too small at native resolution')
    return f'crop={right-left}:{bottom-top}:{left}:{top}'
