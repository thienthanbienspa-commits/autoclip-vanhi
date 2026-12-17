#!/usr/bin/env python3
"""Tải video và tạo phụ đề (không cần AI). Hermes đọc transcript rồi tự chọn clip."""

from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from source_identity import download_github_asset, verify_source
from glossary import prompt as glossary_prompt

JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
ALLOWED_MODELS = {"tiny", "base", "small", "medium", "large-v3"}


def log(msg: str) -> None:
    print(f"[prepare] {msg}", file=sys.stderr, flush=True)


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
        "--write-info-json",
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


def read_info(work: Path) -> dict:
    found = glob.glob(str(work / "source.info.json"))
    if not found:
        return {}
    try:
        with open(found[0], encoding="utf-8") as f:
            data = json.load(f)
        return {
            "title": data.get("title") or "",
            "uploader": data.get("uploader") or data.get("channel") or "",
            "duration": data.get("duration"),
            "video_id": data.get("id") or "",
        }
    except (OSError, json.JSONDecodeError):
        return {}


def srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(segments: list[dict]) -> str:
    lines = []
    for i, seg in enumerate(segments, start=1):
        lines.append(str(i))
        lines.append(f"{srt_time(seg['start'])} --> {srt_time(seg['end'])}")
        lines.append(seg["text"])
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    job_id = os.environ.get("JOB_ID", "").strip()
    if not JOB_ID_RE.fullmatch(job_id):
        fail("JOB_ID chỉ gồm chữ, số, dấu . _ - và tối đa 64 ký tự", 2)

    video_url = os.environ.get("VIDEO_URL", "").strip()
    if not video_url.startswith("https://"):
        fail("VIDEO_URL phải là link https://", 2)

    language = os.environ.get("LANGUAGE", "vi").strip().lower() or "vi"
    model_name = os.environ.get("WHISPER_MODEL", "small").strip().lower() or "small"
    if model_name not in ALLOWED_MODELS:
        fail(f"WHISPER_MODEL phải là một trong: {', '.join(sorted(ALLOWED_MODELS))}", 2)

    work = Path("/tmp/work") / job_id
    out_dir = Path("/tmp/output") / job_id
    work.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    log(f"Tải video: {video_url}")
    source = download(video_url, work)
    source_sha256 = verify_source(source)
    info = read_info(work)

    audio = work / "audio.wav"
    log("Tách âm thanh")
    proc = run([
        "ffmpeg", "-y", "-i", str(source), "-vn", "-ac", "1", "-ar", "16000",
        "-c:a", "pcm_s16le", str(audio),
    ])
    if proc.returncode != 0:
        fail(f"ffmpeg lỗi: {(proc.stderr or '')[-800:]}", 1)

    log(f"Tạo phụ đề bằng Whisper ({model_name}, ngôn ngữ={language})")
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        fail("Thiếu thư viện faster-whisper", 2)

    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    lang_arg = None if language in ("auto", "") else language
    try:
        seg_iter, transcript_info = model.transcribe(
            str(audio), language=lang_arg, vad_filter=True, beam_size=3,
            condition_on_previous_text=False,
            initial_prompt=glossary_prompt(lang_arg)
        )
        segments = []
        for seg in seg_iter:
            text = (seg.text or "").strip()
            if text:
                segments.append({
                    "start": round(float(seg.start), 2),
                    "end": round(float(seg.end), 2),
                    "text": text,
                })
    except Exception as exc:  # noqa: BLE001
        fail(f"Whisper lỗi: {exc}", 1)

    if not segments:
        fail("Không tạo được phụ đề nào (video không có tiếng hoặc quá ngắn)", 1)

    # Probe the actual video so the final silent region is also included in full coverage.
    source_probe=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(source)]))
    stream=next(x for x in source_probe["streams"] if x["codec_type"]=="video")
    duration=float(source_probe["format"]["duration"])

    detected = getattr(transcript_info, "language", None) or lang_arg or ""

    meta = {
        "job_id": job_id,
        "video_url": video_url,
        "title": info.get("title") or "",
        "uploader": info.get("uploader") or "",
        "video_id": info.get("video_id") or "",
        "duration": round(duration, 2),
        "language": detected,
        "whisper_model": model_name,
        "source_file": source.name,
        "source_sha256": source_sha256,
        "source_width": stream["width"],
        "source_height": stream["height"],
        "source_fps": stream.get("avg_frame_rate"),
    }
    transcript = {
        "job_id": job_id,
        "video_url": video_url,
        "title": meta["title"],
        "duration": meta["duration"],
        "language": detected,
        "segments": segments,
        "source_sha256": source_sha256,
    }

    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "transcript.srt").write_text(to_srt(segments), encoding="utf-8")
    (out_dir / "transcript.txt").write_text(
        "".join(seg["text"] + "\n" for seg in segments), encoding="utf-8"
    )

    log(f"Xong: {len(segments)} câu phụ đề, dài {duration:.1f} giây")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("ok=true\n")


if __name__ == "__main__":
    main()


