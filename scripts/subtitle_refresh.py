"""Windowed subtitle refresh: explicit audio coverage, independent short ASR chunks."""
from __future__ import annotations
import array
import math
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

def transcribe_windows(model,audio,clip_start,clip_end,prompt,window_seconds=18,overlap_seconds=1.0):
    """Each word belongs to one nonoverlapping core, context only helps boundary recognition."""
    if not 8<=window_seconds<=24 or not 0<=overlap_seconds<=2:raise ValueError("Invalid ASR window")
    audio=Path(audio)
    parts=[]
    with wave.open(str(audio),"rb") as wav:
        params=wav.getparams();sr=wav.getframerate();length=wav.getnframes()
        if params.nchannels!=1 or params.sampwidth!=2 or sr!=16000:raise ValueError("Expected mono 16kHz PCM")
        core=int(window_seconds*sr);ctx=int(overlap_seconds*sr);duration=min(length/sr,clip_end-clip_start)
        with TemporaryDirectory(prefix="asr-window-",dir=audio.parent) as td:
            for number,left in enumerate(range(0,length,core),1):
                right=min(length,left+core);a=max(0,left-ctx);b=min(length,right+ctx)
                wav.setpos(a);samples=wav.readframes(b-a)
                values=array.array("h");values.frombytes(samples)
                # Only skip near-digital silence; model still decides whether actual speech exists.
                if not values or max(abs(x) for x in values)<30:continue
                f=Path(td)/f"window-{number:03}.wav"
                with wave.open(str(f),"wb") as chunk:
                    chunk.setnchannels(1);chunk.setsampwidth(2);chunk.setframerate(sr);chunk.writeframes(samples)
                segments,_=model.transcribe(str(f),language="vi",beam_size=5,vad_filter=False,
                    word_timestamps=True,condition_on_previous_text=False,initial_prompt=prompt)
                for seg in segments:
                    words=getattr(seg,"words",None)
                    entries=[(w.start,w.end,w.word) for w in words] if words else [(seg.start,seg.end,seg.text)]
                    for start,end,word in entries:
                        if not isinstance(word,str) or not word.strip() or not math.isfinite(start) or not math.isfinite(end) or end<=start:continue
                        start+=a/sr;end+=a/sr;mid=(start+end)/2
                        # Midpoint assigns ownership; clip final output to actual body.
                        if not left/sr<=mid<right/sr:continue
                        start=max(0,start);end=min(duration,end)
                        if end>start:parts.append((start,end,word.strip(),not bool(words)))
    parts.sort(key=lambda x:(x[0],x[1]))
    grouped=[];buffer=[];previous=0.0
    def flush():
        if not buffer:return
        a=buffer[0][0];b=buffer[-1][1];txt=" ".join(x[2] for x in buffer)
        if b>a and txt.strip():grouped.append(dict(start=round(clip_start+a,3),end=round(clip_start+b,3),text=txt))
        buffer.clear()
    last_word=None
    for a,b,word,whole in parts:
        if last_word and word.casefold()==last_word[2].casefold() and a<last_word[1]+.12 and b<=last_word[1]+.45:continue
        last_word=(a,b,word)
        a=max(a,previous);b=min(b,clip_end-clip_start)
        if b<=a:continue
        if buffer and (a-buffer[-1][1]>.75 or len(buffer)>=8 or b-buffer[0][0]>3.2 or whole):flush()
        buffer.append((a,b,word));previous=b
        if whole or word.endswith((".","?","!")):flush()
    flush()
    if not grouped:raise ValueError("ASR did not detect speech in selected body")
    return grouped
