#!/usr/bin/env python3
"""Tải video và cắt clip theo kế hoạch JSON do Hermes gửi (không cần AI)."""

from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import math
from pathlib import Path
from urllib.parse import urlsplit
from source_identity import download_github_asset, verify_source, valid_sha
from screen_roi import validate_roi
from glossary import prompt as glossary_prompt,review as glossary_review
from brand_profile import active,configured,clip_brand,validate_clip,digest
from source_identity import parse_endpoint

JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_CLIPS = 10
MAX_CLIP_SECONDS = 180.0


def log(msg: str) -> None:
    print(f"[cut] {msg}", file=sys.stderr, flush=True)


def fail(msg: str, code: int = 1) -> None:
    log(f"ERROR: {msg}")
    sys.exit(code)


def run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)


def download(url: str, work: Path) -> Path:
    if "/releases/download/" in url or "/releases/assets/" in url:
        return download_github_asset(url, work)

    out_tpl = str(work / "source.%(ext)s")
    base = [
        "yt-dlp",
        "--no-playlist",
        "--no-progress",
        "--no-warnings",
        "--restrict-filenames",
        "-f",
        "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b[height<=1080]/b",
        "--merge-output-format",
        "mp4",
        "-o",
        out_tpl,
    ]
    parsed=urlsplit(url)
    youtube=parsed.scheme=="https" and parsed.hostname in {"youtube.com","www.youtube.com","m.youtube.com","music.youtube.com","youtu.be"} and not parsed.username and not parsed.password
    cookies = os.environ.get("YT_COOKIES", "").strip() if youtube else ""
    if cookies:
        cookie_file = work / "cookies.txt"
        fd=os.open(cookie_file,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f:f.write(cookies+"\n")
        base += ["--cookies", str(cookie_file)]
    proxy = os.environ.get("YT_PROXY_URL", "").strip() if youtube else ""
    if proxy:
        base += ["--proxy", proxy]
    attempts = [
        base + [url],
        base + ["--extractor-args", "youtube:player_client=tv,web_safari", url],
    ]
    last_err = ""
    for args in attempts:
        proc = run(args, cwd=work)
        if proc.returncode == 0:
            break
        last_err = (proc.stderr or proc.stdout or "").strip()[-1500:]
        log("yt-dlp thử lại sau lỗi tải nguồn")
    else:
        if cookies:cookie_file.unlink(missing_ok=True)
        fail("Tải video thất bại; kiểm tra URL và quyền truy cập", 1)
    if cookies:cookie_file.unlink(missing_ok=True)

    files = [
        Path(p)
        for p in glob.glob(str(work / "source.*"))
        if not p.endswith((".info.json", ".part", ".ytdl"))
    ]
    if not files:
        fail("Không tìm thấy file video sau khi tải", 1)
    files.sort(key=lambda p: p.stat().st_size, reverse=True)
    return files[0]


def srt_time(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(subtitles: list[dict], clip_start: float) -> str:
    lines = []
    for i, seg in enumerate(subtitles, start=1):
        lines.append(str(i))
        lines.append(f"{srt_time(seg['start'] - clip_start)} --> {srt_time(seg['end'] - clip_start)}")
        lines.append(seg["text"])
        lines.append("")
    return "\n".join(lines)


def clean_text(value, limit: int = 500) -> str:
    if value is None:
        return ""
    return str(value).strip()[:limit]


def normalize_clip(raw: dict, index: int) -> dict:
    try:
        start = float(raw.get("start"))
        end = float(raw.get("end"))
    except (TypeError, ValueError):
        fail(f"clip {index}: start/end phải là số giây", 2)
    if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start + 0.5:
        fail(f"clip {index}: end phải lớn hơn start ít nhất 0.5 giây", 2)
    if end - start > MAX_CLIP_SECONDS:
        fail(f"clip {index}: clip dài hơn {int(MAX_CLIP_SECONDS)} giây", 2)

    tags = raw.get("hashtags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.replace(",", " ").split() if t.strip()]
    if not isinstance(tags, list):
        tags = []
    tags = [clean_text(t, 60) for t in tags if clean_text(t, 60)]

    raw_subs = raw.get("subtitles") or []
    subs = []
    if isinstance(raw_subs, list):
        for s in raw_subs:
            if not isinstance(s, dict):
                continue
            text = clean_text(s.get("text"), 300)
            if not text:
                continue
            try:
                s_start = float(s.get("start"))
                s_end = float(s.get("end"))
            except (TypeError, ValueError):
                continue
            if s_end <= s_start:
                continue
            s_start = max(s_start, start)
            s_end = min(s_end, end)
            if s_end <= s_start:
                continue
            subs.append({"start": round(s_start, 2), "end": round(s_end, 2), "text": text})

    style = clean_text(raw.get("style") or "pro", 20).lower()
    layout = clean_text(raw.get("layout") or "full", 20).lower()
    if style not in ("pro", "legacy") or layout not in ("screen", "zoom", "full"):
        fail(f"clip {index}: style phải là pro/legacy và layout là screen/zoom/full", 2)
    roi=validate_roi(raw.get("screen_roi"))
    if roi is not None and layout!="screen":fail("Custom screen_roi requires screen layout",2)
    title_lines = raw.get("title_lines")
    if not isinstance(title_lines, list) or not 1 <= len(title_lines) <= 2:
        title_lines = None
    else:
        title_lines = [clean_text(t, 64) for t in title_lines]

    p=active()
    if configured():validate_clip(raw,p)
    return {
        "style": style,
        "layout": layout,
        "screen_roi": roi,
        "visual_ids": raw.get("visual_ids",[]),
        "title_lines": title_lines,
        "speaker": clean_text(raw.get("speaker") or p["speaker"], 60),
        "brand": clean_text(raw.get("brand") or p["website"].removeprefix("https://"), 80),
        "series": clean_text(raw.get("series") or p["series"], 80),
        "legal_notice": raw.get("legal_notice") is True,
        "start": round(start, 2),
        "end": round(end, 2),
        "title": clean_text(raw.get("title"), 200),
        "caption": clean_text(raw.get("caption"), 1000),
        "hashtags": tags,
        "subtitles": subs,
    }


def build_filter(aspect: str, sub_file: str | None) -> tuple[str, str]:
    if aspect == "vertical":
        chain = (
            "[0:v]split=2[bg][fg];"
            "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:5[bg];"
            "[fg]scale=1080:1920:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2[base]"
        )
        font_size = 9
        margin_v = 24
        last_input = "base"
    elif aspect == "horizontal":
        chain = (
            "[0:v]scale=1280:720:force_original_aspect_ratio=decrease,"
            "pad=1280:720:(ow-iw)/2:(oh-ih)/2[base]"
        )
        font_size = 10
        margin_v = 16
        last_input = "base"
    else:
        chain = "[0:v]null[base]"
        font_size = 10
        margin_v = 16
        last_input = "base"

    if sub_file:
        style = (
            f"FontName=DejaVu Sans,FontSize={font_size},Outline=2,Shadow=0,"
            f"BorderStyle=1,Alignment=2,MarginV={margin_v}"
        )
        chain += f";[{last_input}]subtitles=filename='{sub_file}':force_style='{style}'[vout]"
        vout = "vout"
    else:
        chain = chain.replace("[base]", "[vout]")
        vout = "vout"
    return chain, vout


def refresh_subtitles(model, source, clip, work, index):
    """Re-transcribe only selected source interval with word timing; no rough-text fallback."""
    audio=work/f"asr-{index:04d}.wav"
    subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y",
                    "-ss",str(clip["start"]),"-i",str(source),"-t",str(clip["end"]-clip["start"]),
                    "-vn","-ac","1","-ar","16000",str(audio)],check=True)
    from subtitle_refresh import transcribe_windows
    try:
        return transcribe_windows(model,audio,clip["start"],clip["end"],glossary_prompt("vi"))
    finally:
        audio.unlink(missing_ok=True)


def render_one(index,clip,source,out_dir,work,aspect,refresh,video_url):
    """Render into a private staging directory. Return metadata only on full success."""
    stem = f"clip-{index:02d}"
    out_video = out_dir / f"{stem}.mp4"
    sub_name = f"{stem}.srt" if clip["subtitles"] else None
    raw_name = f"{stem}-raw.srt" if sub_name else None
    if sub_name:
        raw_text=to_srt(clip["subtitles"],clip["start"])
        (out_dir / sub_name).write_text(raw_text,encoding="utf-8")
        (out_dir / raw_name).write_text(raw_text,encoding="utf-8")

    if aspect == "vertical" and clip["style"] == "pro":
        from shorts_pro import render, editorial_title
        source_srt = out_dir / sub_name if sub_name else work / f"{stem}-empty.srt"
        if not sub_name:
            source_srt.write_text("", encoding="utf-8")
        lines = tuple(clip["title_lines"]) if clip["title_lines"] else editorial_title(clip["title"])
        legal = clip["legal_notice"] or bool(re.search(r"pháp luật|pháp lý|luật sư",clip["title"],re.I))
        log(f"Render Pro {stem}, layout={clip['layout']}")
        render(source, source_srt, out_video, lines, clip["speaker"], clip["brand"],
               clip["series"], clip["layout"], legal, 4, clip["start"],
               clip["end"]-clip["start"], False,screen_roi=clip.get("screen_roi"))
        if not sub_name:
            out_video.with_suffix(".srt").unlink(missing_ok=True)
    else:
        filter_graph, vout = build_filter(aspect, sub_name)
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{clip['start']:.3f}",
            "-to", f"{clip['end']:.3f}",
            "-i", str(source.resolve()),
            "-filter_complex", filter_graph,
            "-map", f"[{vout}]",
            "-map", "0:a:0?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
            "-movflags", "+faststart",
            str(out_video.resolve()),
        ]
        log(f"Cắt {stem}: {clip['start']:.1f}s -> {clip['end']:.1f}s")
        proc = run(cmd, cwd=out_dir)
        if proc.returncode != 0 or not out_video.is_file() or out_video.stat().st_size == 0:
            raise RuntimeError(f"{stem}: ffmpeg failed; cannot silently drop subtitles")

    review_name=f"{stem}-caption-review.json" if raw_name else None
    if raw_name:glossary_review(out_dir/raw_name,out_dir/review_name)
    post = {
        "index": index,
        "style": clip["style"] if aspect == "vertical" else "legacy",
        "layout": clip["layout"],
        "screen_roi":clip.get("screen_roi"),
        "visual_ids":clip.get("visual_ids",[]),
        "caption_review":review_name,
        "title": clip["title"],
        "caption": clip["caption"],
        "hashtags": clip["hashtags"],
        "start": clip["start"],
        "end": clip["end"],
        "source_duration": round(clip["end"] - clip["start"], 2),
        "outro_seconds": 3 if aspect=="vertical" and clip["style"]=="pro" else 0,
        "duration": round(clip["end"]-clip["start"]+(3 if aspect=="vertical" and clip["style"]=="pro" else 0),2),
        "subtitle_status": "machine_asr_refresh_needs_review" if refresh else "source_transcript_needs_review",
        "source_url": video_url,
        **({"project_id":configured()["project_id"],"brand_sha256":digest(configured())} if configured() else {}),
        "video": out_video.name,
        "subtitles": sub_name,
        "raw_subtitles": raw_name,
    }
    (out_dir / f"{stem}-post.json").write_text(
        json.dumps(post, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if not out_video.is_file() or not out_video.stat().st_size:
        raise RuntimeError("Empty render")
    return {"index":index,"video":out_video.name,"subtitles":sub_name,
            "raw_subtitles":raw_name,"caption_review":review_name,"post":f"{stem}-post.json","title":clip["title"],
            "start":clip["start"],"end":clip["end"]}


def main() -> None:
    job_id = os.environ.get("JOB_ID", "").strip()
    if not JOB_ID_RE.fullmatch(job_id):
        fail("JOB_ID chỉ gồm chữ, số, dấu . _ - và tối đa 64 ký tự", 2)

    video_url = os.environ.get("VIDEO_URL", "").strip()
    if not video_url.startswith("https://"):
        fail("VIDEO_URL phải là link https://", 2)

    p=configured()
    if p:
        p=active();parse_endpoint(video_url,p["repository"])
        if os.environ.get("BRAND_SHA256")!=digest(p):fail("Missing or stale render brand digest",2)
    aspect = os.environ.get("ASPECT", "vertical").strip().lower() or "vertical"
    if aspect in ("9:16", "shorts", "tiktok", "reels"):
        aspect = "vertical"
    elif aspect in ("16:9", "wide"):
        aspect = "horizontal"
    if aspect not in ("vertical", "horizontal", "original"):
        fail("ASPECT phải là vertical, horizontal hoặc original", 2)

    try:
        raw_clips = json.loads(os.environ.get("CLIPS", ""))
    except json.JSONDecodeError as exc:
        fail(f"CLIPS không phải JSON hợp lệ: {exc}", 2)
    if not isinstance(raw_clips, list) or not raw_clips:
        fail("CLIPS phải là mảng JSON có ít nhất 1 clip", 2)
    if len(raw_clips) > MAX_CLIPS:
        fail(f"CLIPS tối đa {MAX_CLIPS} clip", 2)

    offset=int(os.environ.get("CLIP_OFFSET","0"))
    if not 0<=offset<=1000000:fail("Invalid clip offset",2)
    clip_indices=json.loads(os.environ.get("CLIP_INDICES","null"))
    if clip_indices is None:clip_indices=list(range(offset+1,offset+len(raw_clips)+1))
    if not isinstance(clip_indices,list) or len(clip_indices)!=len(raw_clips) or any(type(i) is not int or not 1<=i<=1002560 for i in clip_indices) or clip_indices!=sorted(set(clip_indices)):
        fail("Invalid clip indices",2)
    clips = [normalize_clip(c,i) for i,c in zip(clip_indices,raw_clips)]
    work = Path("/tmp/work") / job_id
    out_dir = Path("/tmp/output") / job_id
    work.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    log(f"Tải video: {video_url}")
    source = download(video_url,work)
    source_sha256=verify_source(source,os.environ.get("SOURCE_SHA256") or None)
    source_info=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(source)]))
    source_duration=float(source_info["format"]["duration"])
    if not math.isfinite(source_duration) or source_duration<=0 or not {"video","audio"}.issubset({x.get("codec_type") for x in source_info["streams"]}):
        fail("Invalid source or missing video/audio",2)
    plan_sha256=os.environ.get("PLAN_SHA256") or None
    if plan_sha256 and not valid_sha(plan_sha256):fail("Invalid plan fingerprint",2)
    refresh=os.environ.get("REFRESH_SUBTITLES","false").lower()=="true"
    model=None
    if refresh:
        from faster_whisper import WhisperModel
        name=os.environ.get("SUBTITLE_MODEL","medium")
        if name not in {"small","medium"}:fail("Invalid subtitle model",2)
        log(f"Load Whisper {name} once for batch")
        model=WhisperModel(name,device="cpu",compute_type="int8",cpu_threads=4,num_workers=1)


    manifest_clips = []
    failures=[]
    def write_manifest(status):
        manifest={"job_id":job_id,"video_url":video_url,"aspect":aspect,
                  "status":status,"expected_clip_count":len(clips),"expected_indices":clip_indices,
                  "plan_sha256":plan_sha256,"source_sha256":source_sha256,"failed":failures,
                  "clip_count":len(manifest_clips),"clips":manifest_clips}
        if p:manifest.update(project_id=p["project_id"],brand_sha256=digest(p))
        tmp=out_dir/"manifest.tmp"
        tmp.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
        tmp.replace(out_dir/"manifest.json")
    def checkpoint(status):
        write_manifest(status)
    checkpoint("partial")
    for index,clip in zip(clip_indices,clips):
        started=time.monotonic()
        attempts=0
        try:
            if clip["end"]>source_duration+.10:
                raise ValueError("Clip interval exceeds actual source")
            if refresh:
                log(f"Transcribe selected span {index}: {clip['start']}-{clip['end']}")
                clip["subtitles"]=refresh_subtitles(model,source,clip,work,index)
            # One bounded retry of render only; reuse ASR and do not rerun an entire batch.
            while True:
                attempts+=1
                try:
                    with tempfile.TemporaryDirectory(prefix=f"stage-{index}-",dir=work) as tmp:
                        stage=Path(tmp)
                        entry=render_one(index,clip,source,stage,work,aspect,refresh,video_url)
                        # Commit the files before updating the manifest; unlisted files are never QA-approved.
                        for path in stage.iterdir():
                            path.replace(out_dir/path.name)
                    entry.update(attempts=attempts,elapsed_seconds=round(time.monotonic()-started,2))
                    manifest_clips.append(entry)
                    break
                except (OSError,subprocess.CalledProcessError,RuntimeError) as exc:
                    if attempts>=2:raise
                    log(f"Clip {index}: render attempt failed; retrying once ({type(exc).__name__})")
        except (Exception,SystemExit) as exc:
            failures.append({"index":index,"error_type":type(exc).__name__,"error":str(exc)[:400],"attempts":attempts})
            log(f"Clip {index} failed; continuing ({type(exc).__name__})")
        checkpoint("partial")

    write_manifest("partial" if failures else "completed")
    if failures:fail(f"{len(failures)} clip(s) failed; completed clips preserved",1)

    log(f"Xong: {len(manifest_clips)} clip trong {out_dir}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("ok=true\n")


if __name__ == "__main__":
    main()


