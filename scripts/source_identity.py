"""Validate private GitHub asset endpoints and bind a source to its exact bytes."""
from __future__ import annotations
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

COMPONENT=r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}"
RELEASE=re.compile(rf"https://github\.com/({COMPONENT})/({COMPONENT})/releases/download/({COMPONENT})/({COMPONENT})")
ASSET=re.compile(rf"https://api\.github\.com/repos/({COMPONENT})/({COMPONENT})/releases/assets/([0-9]+)")
SHA=re.compile(r"[a-f0-9]{64}")

def valid_sha(value):
    return isinstance(value,str) and SHA.fullmatch(value) is not None

def sha256_file(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
    return h.hexdigest()

def verify_source(path,expected=None):
    if expected and not valid_sha(expected):raise ValueError("Invalid source SHA256")
    actual=sha256_file(path)
    if expected and actual!=expected:raise ValueError("Source bytes changed since prepare; use the original asset or prepare again")
    return actual

def parse_endpoint(url,repository=None):
    """Only exact GitHub URLs; never attach the token to an arbitrary host."""
    m=RELEASE.fullmatch(url)
    kind="release"
    if not m:
        m=ASSET.fullmatch(url);kind="asset"
    if not m:raise ValueError("Refused noncanonical GitHub release/asset URL")
    parts=m.groups()
    repo="/".join(parts[:2])
    if repository and repo.lower()!=repository.lower():
        raise ValueError("Private source must belong to the current repository")
    return kind,repo,parts[2:]

def download_github_asset(url,work):
    from brand_profile import configured
    p=configured()
    repo_env=os.environ.get("GITHUB_REPOSITORY") or (p["repository"] if p else None)
    kind,repo,fields=parse_endpoint(url,repo_env)
    token=os.environ.get("WORKER_TOKEN","").strip()
    if not token:raise ValueError("Missing WORKER_TOKEN")
    headers=["-H",f"Authorization: Bearer {token}"]
    # Keep curl diagnostics out of logs: redirects may contain signed URLs.
    def curl(extra, endpoint):
        result=subprocess.run(["curl","-fsSL","--proto","=https","--proto-redir","=https","--connect-timeout","30","--retry","2",*headers,*extra,endpoint],capture_output=True)
        if result.returncode:raise RuntimeError("Private GitHub asset request failed")
        return result.stdout
    if kind=="release":
        tag,name=fields
        info=json.loads(curl(["-H","Accept: application/vnd.github+json"],f"https://api.github.com/repos/{repo}/releases/tags/{tag}"))
        asset=next((a.get("url") for a in info.get("assets",[]) if a.get("name")==name),None)
        if not isinstance(asset,str):raise ValueError("No matching release asset")
        k,_,_=parse_endpoint(asset,repo)
        if k!="asset":raise ValueError("Release asset endpoint mismatch")
    else:
        asset=url
    dest=Path(work)/"source.mp4"
    tmp=dest.with_suffix(".download")
    try:
        curl(["-o",str(tmp),"-H","Accept: application/octet-stream"],asset)
        if not tmp.is_file() or not tmp.stat().st_size:raise RuntimeError("Empty source")
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest
